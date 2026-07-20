import asyncio
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import jwt

from .config import config
from .keys import load_signing_key
from .secrets_filter import redact_known_secrets

_KID, _PEM, _JWK = load_signing_key(config.RS_PRIVATE_KEY_PEM)

# (user_sub, project_id) → (session_token, expires_at_aware)
_session_cache: dict[tuple[str, str], tuple[str, datetime]] = {}
_cache_lock = asyncio.Lock()
SESSION_REFRESH_SLACK = timedelta(seconds=60)


def public_jwk() -> dict:
    return _JWK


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


async def derive_session_token(user_sub: str, project_id: str) -> str:
    key = (user_sub, project_id)
    now = datetime.now(timezone.utc)

    cached = _session_cache.get(key)
    if cached and cached[1] - SESSION_REFRESH_SLACK > now:
        return cached[0]

    async with _cache_lock:
        cached = _session_cache.get(key)
        if cached and cached[1] - SESSION_REFRESH_SLACK > now:
            return cached[0]

        bearer = _mint_internal_jwt(user_sub)
        async with httpx.AsyncClient(timeout=10.0) as http:
            resp = await http.post(
                config.PORTAL_DERIVE_URL,
                headers={"Authorization": f"Bearer {bearer}"},
                json={"user_sub": user_sub, "project_id": project_id},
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
            raise RuntimeError(
                f"derive-session-token failed: {resp.status_code} {body}{hint}"
            )
        body = resp.json()
        session_token = body["session_token"]
        expires_at = datetime.fromisoformat(body["expires_at"].replace("Z", "+00:00"))
        _session_cache[key] = (session_token, expires_at)
        return session_token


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
    / ``put_object`` / ``get_object``; per-op parameters (bucket, key, name,
    region, prefix, continuation_token, expires) ride in ``**params``.

    On a non-200 the portal returns a flat envelope
    ``{"error", "detail", "code", "status"}`` (see the endpoint contract §5). We
    surface HTTP status + top-level ``code`` + human ``detail`` in the raised
    ``RuntimeError`` so the agent can react to actionable codes
    (``storage_not_ready``, ``bucket_conflict``, ``invalid_bucket_name``,
    ``bucket_not_found``). The body is redacted first — the portal shouldn't echo
    secrets, but MCP01 says don't forward one if it ever does.
    """
    bearer = _mint_storage_jwt(user_sub)
    request_body = {"user_sub": user_sub, "project_id": project_id, "op": op, **params}
    async with httpx.AsyncClient(timeout=15.0) as http:
        resp = await http.post(
            config.PORTAL_STORAGE_DERIVE_URL,
            headers={"Authorization": f"Bearer {bearer}"},
            json=request_body,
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
        raise RuntimeError(f"storage {op} failed ({resp.status_code}){suffix}: {detail}")
    return resp.json()
