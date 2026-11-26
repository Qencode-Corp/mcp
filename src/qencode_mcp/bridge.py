import asyncio
import logging
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import jwt

from .config import config
from .errors import BridgeError, LivestreamError, StorageError
from .keys import load_signing_key
from .secrets_filter import redact_known_secrets

logger = logging.getLogger(__name__)

_KID, _PEM, _JWK = load_signing_key(config.RS_PRIVATE_KEY_PEM)

# (user_sub, project_id) → (session_token, player_license_key, expires_at_aware)
# ``player_license_key`` is the per-user Qencode Player site-key the portal
# mints alongside the session token (§6.2 derive response). It is a PUBLIC
# client-side key (see server/widgets.py), never a credential, and may be
# ``None`` when the portal has not been upgraded yet or the project has no
# dedicated MCP player configured — callers fall back to the shared env key.
_session_cache: dict[tuple[str, str], tuple[str, str | None, datetime]] = {}
_cache_lock = asyncio.Lock()
SESSION_REFRESH_SLACK = timedelta(seconds=60)


def public_jwk() -> dict:
    return _JWK


async def _portal_post(
    url: str,
    *,
    headers: dict[str, str],
    json: dict[str, Any],
    label: str,
) -> httpx.Response:
    """POST to a portal derive endpoint; never surface a raw httpx timeout.

    The timeout is ``config.PORTAL_DERIVE_TIMEOUT`` (default 30 s) so we outlast
    the portal handler instead of aborting first. Transport failures are
    translated to :class:`BridgeError` naming the endpoint, elapsed time, and
    exception type — ``httpx.ReadTimeout.__str__`` is empty, which used to
    reach the user as ``Error executing tool transcode_video:`` with nothing
    after the colon.
    """
    started = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=config.PORTAL_DERIVE_TIMEOUT) as http:
            return await http.post(url, headers=headers, json=json)
    except httpx.RequestError as exc:
        elapsed = time.monotonic() - started
        detail = f"{label} request to {url} failed after {elapsed:.1f}s: {type(exc).__name__}"
        # URL and timing stay server-side; the model gets only the label.
        logger.warning("bridge transport failure: %s", detail)
        raise BridgeError(
            f"{label} request failed ({type(exc).__name__})", detail=detail
        ) from exc


def _mint_internal_jwt(user_sub: str) -> str:
    now = int(time.time())
    payload = {
        "iss": config.RESOURCE_URL,
        "aud": config.PORTAL_DERIVE_URL,
        "exp": now + 60,
        "iat": now,
        "jti": secrets.token_urlsafe(16),
        "purpose": "derive_session_token",
        "mcp_user_sub": user_sub,
        "mcp_instance_id": config.MCP_INSTANCE_ID,
    }
    return jwt.encode(payload, _PEM, algorithm="ES256", headers={"kid": _KID})


async def _derive_session(user_sub: str, project_id: str) -> tuple[str, str | None]:
    """Return ``(session_token, player_license_key)`` for the user/project.

    Both come from the same portal derive response and share its expiry, so
    they are cached together. ``player_license_key`` may be ``None``.
    """
    key = (user_sub, project_id)
    now = datetime.now(timezone.utc)

    cached = _session_cache.get(key)
    if cached and cached[2] - SESSION_REFRESH_SLACK > now:
        return cached[0], cached[1]

    async with _cache_lock:
        cached = _session_cache.get(key)
        if cached and cached[2] - SESSION_REFRESH_SLACK > now:
            return cached[0], cached[1]

        bearer = _mint_internal_jwt(user_sub)
        resp = await _portal_post(
            config.PORTAL_DERIVE_URL,
            headers={"Authorization": f"Bearer {bearer}"},
            json={"user_sub": user_sub, "project_id": project_id},
            label="derive-session-token",
        )
        if resp.status_code != 200:
            # Portal has historically echoed the *whole* JWT we sent
            # (Authorization header value) back in 401 bodies during
            # QA outages. Scrub before we let the body cross into a
            # RuntimeError that may flow to logs / agent context.
            # MCP01 / THREAT_MODEL.md §1 A1+A2.
            body = redact_known_secrets(resp.text[:300])
            hint = ""
            # We've hit two distinct server-side outages on portal-qa during
            # L3 bring-up; both look like opaque "auth" failures from the
            # client side but neither has anything to do with our JWT.
            # Detecting them explicitly turns hours-of-debugging into a
            # one-liner. See ASSUMPTIONS.md ("Portal /internal/...").
            if resp.status_code == 401 and "alg value is not allowed" in body:
                # Portal's global OAuth2Middleware (jose, HS256) caught the
                # request *before* routing because the /internal/mcp/...
                # route is missing from portal main.py — i.e. portal was
                # redeployed without the MCP router included.
                hint = (
                    " — looks like portal's MCP router was dropped from the "
                    "deploy: OAuth2Middleware is catching the request because "
                    "there's no /internal/mcp/derive-session-token handler. "
                    "Ask the portal team to restore the internal_mcp router."
                )
            elif resp.status_code == 502 and "upstream" in body.lower():
                # Portal's MCP handler validated our JWT and did the project
                # lookup, then went to exchange the project's API key for an
                # access-token against the Qencode API — and that call came
                # back with an in-band error envelope. Most common cause is
                # portal pointing at the WRONG api base (e.g. api.qencode.com
                # from QA, where our project simply does not exist, yielding
                # `{"error": 3, "message": "API key not found!"}`). Portal
                # wraps it as 502 "upstream access_token error".
                hint = (
                    " — portal accepted our JWT but its upstream exchange "
                    "for an access_token returned an error envelope. The "
                    "most common cause we've seen is portal pointing at the "
                    "PROD Qencode API (`api.qencode.com`) from a QA portal "
                    "instance, where our QA project's API key does not "
                    "exist. Ask portal team to verify the `QENCODE_API_*` "
                    "envvar on QA instances and to check their log at the "
                    "matching timestamp for the exact upstream URL + body."
                )
            detail = f"derive-session-token failed: {resp.status_code} {body}{hint}"
            # Body excerpt and the operational hint stay server-side (QCD-5490);
            # the model gets the status code only. ``body`` is already redacted.
            logger.warning("bridge derive failure: %s", detail)
            raise BridgeError(
                f"derive-session-token failed: portal returned HTTP {resp.status_code}",
                detail=detail,
            )
        body = resp.json()
        session_token = body["session_token"]
        player_license_key = body.get("player_license_key")
        expires_at = datetime.fromisoformat(body["expires_at"].replace("Z", "+00:00"))
        _session_cache[key] = (session_token, player_license_key, expires_at)
        return session_token, player_license_key


async def derive_session_token(user_sub: str, project_id: str) -> str:
    """Return the short-lived Qencode session token for the user/project."""
    session_token, _ = await _derive_session(user_sub, project_id)
    return session_token


async def derive_player_license_key(user_sub: str, project_id: str) -> str | None:
    """Return the per-user Qencode Player license key, or ``None`` if unset.

    Shares the same cached portal derive call as ``derive_session_token`` — a
    public client-side site-key, safe to hand to the (client-side) player
    widget. Returns ``None`` when the portal did not include one.
    """
    _, player_license_key = await _derive_session(user_sub, project_id)
    return player_license_key


def _mint_storage_jwt(user_sub: str) -> str:
    """Mint the per-request ES256 JWT for the Media Storage bridge (QCD-4441).

    Mirrors ``_mint_internal_jwt`` but binds ``aud`` to the storage endpoint and
    sets ``purpose=derive_storage_access`` so a token minted for one endpoint can
    never be replayed against the other (defense-in-depth on top of the portal's
    ``jti`` replay guard).
    """
    now = int(time.time())
    payload = {
        "iss": config.RESOURCE_URL,
        "aud": config.PORTAL_STORAGE_DERIVE_URL,
        "exp": now + 60,
        "iat": now,
        "jti": secrets.token_urlsafe(16),
        "purpose": "derive_storage_access",
        "mcp_user_sub": user_sub,
        "mcp_instance_id": config.MCP_INSTANCE_ID,
    }
    return jwt.encode(payload, _PEM, algorithm="ES256", headers={"kid": _KID})


async def derive_storage_access(
    user_sub: str, project_id: str, op: str, **params: Any
) -> dict[str, Any]:
    """Call the portal ``derive-storage-access`` endpoint for one storage op.

    Unlike ``derive_session_token`` there is no caching: each op is distinct and
    presigned URLs are per-key/method, so every call mints a fresh 60 s JWT and
    POSTs. ``op`` is one of ``list_buckets`` / ``create_bucket`` / ``list_objects``
    / ``put_object`` / ``get_object`` / ``exists``; per-op parameters (bucket, key, name,
    region, prefix, continuation_token, expires) ride in ``**params``.

    On a non-200 the portal returns a flat envelope
    ``{"error", "detail", "code", "status"}`` (see the endpoint contract §5). We
    surface HTTP status + top-level ``code`` + human ``detail`` in the raised
    :class:`~.errors.StorageError` (a ``RuntimeError`` subclass; message text
    unchanged) so the agent can react to actionable codes (``storage_not_ready``,
    ``bucket_conflict``, ``invalid_bucket_name``, ``bucket_not_found``) and usage
    analytics can classify it as a handled ``tool_error`` (``code`` →
    ``error_detail``). The body is redacted first — the portal shouldn't echo
    secrets, but MCP01 says don't forward one if it ever does.
    """
    bearer = _mint_storage_jwt(user_sub)
    request_body = {"user_sub": user_sub, "project_id": project_id, "op": op, **params}
    resp = await _portal_post(
        config.PORTAL_STORAGE_DERIVE_URL,
        headers={"Authorization": f"Bearer {bearer}"},
        json=request_body,
        label=f"derive-storage-access {op}",
    )
    if resp.status_code != 200:
        detail = resp.text[:300]
        code = ""
        try:
            data = resp.json()
        except ValueError:
            data = None
        if isinstance(data, dict):
            detail = str(data.get("detail") or detail)[:300]
            code = str(data.get("code") or "")[:100]
        detail = redact_known_secrets(detail)
        code = redact_known_secrets(code)
        suffix = f" [{code}]" if code else ""
        # Typed (StorageError) so usage analytics classifies it as a handled
        # tool_error + storage category with ``code`` as error_detail, instead of
        # an ``unexpected`` crash. Message text is unchanged (RuntimeError subclass).
        raise StorageError(
            f"storage {op} failed ({resp.status_code}){suffix}: {detail}",
            code=code,
            status=resp.status_code,
        )
    return resp.json()


def _mint_livestream_jwt(user_sub: str) -> str:
    """Mint the per-request ES256 JWT for the live-streaming bridge (QCD-4904).

    ``aud`` is the livestream derive URL and ``purpose`` is
    ``derive_livestream_access``, so this bearer cannot be replayed against
    the session or storage endpoints.
    """
    now = int(time.time())
    payload = {
        "iss": config.RESOURCE_URL,
        "aud": config.PORTAL_LIVESTREAM_DERIVE_URL,
        "exp": now + 60,
        "iat": now,
        "jti": secrets.token_urlsafe(16),
        "purpose": "derive_livestream_access",
        "mcp_user_sub": user_sub,
        "mcp_instance_id": config.MCP_INSTANCE_ID,
    }
    return jwt.encode(payload, _PEM, algorithm="ES256", headers={"kid": _KID})


def _livestream_error(op: str, resp: httpx.Response) -> LivestreamError:
    """Turn a non-200 portal body into a LivestreamError, keeping extra fields."""
    detail = resp.text[:300]
    code = ""
    extra: dict[str, Any] = {}
    try:
        data = resp.json()
    except ValueError:
        data = None
    if isinstance(data, dict):
        detail = str(data.get("detail") or detail)[:300]
        code = str(data.get("code") or "")[:100]
        extra = {k: v for k, v in data.items() if k not in {"error", "detail", "code"}}
    detail = redact_known_secrets(detail)
    code = redact_known_secrets(code)
    suffix = f" [{code}]" if code else ""
    return LivestreamError(
        f"livestream {op} failed ({resp.status_code}){suffix}: {detail}",
        code=code,
        status=resp.status_code,
        detail=detail,
        extra=extra,
    )


async def derive_livestream_access(
    user_sub: str, project_id: str, op: str, **params: Any
) -> dict[str, Any]:
    """Call the portal ``derive-livestream-access`` endpoint for one live op.

    No caching: the portal holds the live API key and the 24-hour bearer.
    ``op`` is one of the names in the QCD-4904 contract; per-op fields ride in
    ``**params``. A ``503 live_project_busy`` (another request is still creating
    the first live project) is retried once.

    Non-200 becomes :class:`~.errors.LivestreamError`. Portal fields other than
    ``error`` / ``detail`` / ``code`` are kept on ``extra`` (``live_projects``,
    ``stream_status``).
    """
    request_body = {"user_sub": user_sub, "project_id": project_id, "op": op, **params}
    url = config.PORTAL_LIVESTREAM_DERIVE_URL
    label = f"derive-livestream-access {op}"

    async def _post() -> httpx.Response:
        bearer = _mint_livestream_jwt(user_sub)
        return await _portal_post(
            url,
            headers={"Authorization": f"Bearer {bearer}"},
            json=request_body,
            label=label,
        )

    resp = await _post()
    if resp.status_code == 503:
        err = _livestream_error(op, resp)
        if err.code == "live_project_busy":
            resp = await _post()
            if resp.status_code == 200:
                body = resp.json()
                if not isinstance(body, dict):
                    raise LivestreamError(
                        f"livestream {op} failed ({resp.status_code}): response was not an object",
                        status=resp.status_code,
                    )
                return body
            raise _livestream_error(op, resp)
        raise err
    if resp.status_code != 200:
        raise _livestream_error(op, resp)
    body = resp.json()
    if not isinstance(body, dict):
        raise LivestreamError(
            f"livestream {op} failed ({resp.status_code}): response was not an object",
            status=resp.status_code,
        )
    return body
