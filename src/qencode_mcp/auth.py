import asyncio
import contextvars
import json
import time
from dataclasses import dataclass

import httpx
import jwt
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.types import CallToolResult, TextContent

from .config import config
from .errors import ReauthRequiredError

# Short reasons on a rejected Bearer. One row per refused /mcp request.
# The token itself is never stored. See usage/auth_log.py.
MISSING_TOKEN = "missing_token"
EXPIRED = "expired"
WRONG_AUDIENCE_OR_ISSUER = "wrong_audience_or_issuer"
BAD_SIGNATURE = "bad_signature"
UNKNOWN_SIGNING_KEY = "unknown_signing_key"
INVALID_CLAIMS = "invalid_claims"
INSUFFICIENT_SCOPE = "insufficient_scope"


@dataclass(frozen=True, slots=True)
class AuthFailure:
    """Why a Bearer was refused, plus identity only when the signature verified."""

    reason: str
    user_sub: str = ""
    client_id: str = ""
    project_id: str = ""
    # Existing ``tool_usage.scope_required`` column. Set only for insufficient_scope.
    scope_required: str = ""


_auth_failure: contextvars.ContextVar[AuthFailure | None] = contextvars.ContextVar(
    "qencode_auth_failure", default=None
)


def take_auth_failure() -> AuthFailure | None:
    """Return the failure recorded by the latest ``verify_token``, then clear it."""
    failure = _auth_failure.get()
    _auth_failure.set(None)
    return failure


def _note_failure(failure: AuthFailure) -> None:
    _auth_failure.set(failure)


class AccessTokenWithClaims(AccessToken):
    sub: str
    qencode_project_id: str
    qencode_account_id: str
    # Portal sets this on a refresh that finds the grant idle for 30 days.
    # The refresh itself succeeded; the RS refuses tools until a real login.
    reauth_required: bool = False


_jwks_cache: dict | None = None
_jwks_expires: float = 0.0
_jwks_lock = asyncio.Lock()
_JWKS_TTL = 300

# QCD-5446: claims every access token must carry (oauth-spec §5.1). PyJWT only
# checks `exp` when present, so without `require` a token minted without `exp`
# would never expire.
_REQUIRED_CLAIMS = ["exp", "iat", "sub", "aud", "iss"]
# Clock skew tolerated on exp / iat.
_LEEWAY_SECONDS = 30
# Upper bound on `exp - iat`. The AS issues 1 h tokens; anything far longer is
# mis-issued and could not be revoked (no jti cache or introspection on the RS).
_MAX_TOKEN_LIFETIME_SECONDS = 24 * 3600


async def _fetch_jwks(force: bool = False) -> dict:
    global _jwks_cache, _jwks_expires
    now = time.time()
    if not force and _jwks_cache and now < _jwks_expires:
        return _jwks_cache
    async with _jwks_lock:
        if not force and _jwks_cache and now < _jwks_expires:
            return _jwks_cache
        async with httpx.AsyncClient(timeout=5.0) as http:
            resp = await http.get(config.AS_JWKS_URL)
        resp.raise_for_status()
        _jwks_cache = resp.json()
        _jwks_expires = now + _JWKS_TTL
        return _jwks_cache


def _find_jwk(jwks: dict, kid: str) -> dict | None:
    """The RS256 signing key with this ``kid``.

    Keys published for another purpose (``use`` other than ``sig``) or another
    algorithm (``alg`` other than ``RS256``, or a non-RSA ``kty``) are skipped
    even when the ``kid`` matches. Absent ``use`` / ``alg`` are allowed.
    """
    for k in jwks.get("keys", []):
        if k.get("kid") != kid:
            continue
        if k.get("use") not in (None, "sig"):
            continue
        if k.get("alg") not in (None, "RS256"):
            continue
        if k.get("kty") != "RSA":
            continue
        return k
    return None


def _claims_shape_ok(claims: dict) -> bool:
    """QCD-5446: checks PyJWT's ``require`` does not cover.

    ``require`` only rejects absent / null claims, so an empty ``sub`` would pass.
    Also caps ``exp - iat`` so a mis-issued long-lived token is refused.
    """
    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub.strip():
        return False
    try:
        lifetime = int(claims["exp"]) - int(claims["iat"])
    except (KeyError, TypeError, ValueError):
        return False
    return 0 < lifetime <= _MAX_TOKEN_LIFETIME_SECONDS


def _claim_flag(value: object) -> bool:
    """True only for an explicit truthy claim (bool, 1, or the strings ``true`` / ``1``)."""
    if value is True or value == 1:
        return True
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1"}
    return False


def _reauth_required(claims: dict) -> bool:
    qencode = claims.get("qencode") or {}
    return _claim_flag(claims.get("reauth_required")) or _claim_flag(qencode.get("reauth_required"))


def _verified_identity(token: str, public_key: object) -> tuple[str, str, str]:
    """``(sub, client_id, project_id)`` from a signature-valid token.

    Used after ``exp`` / ``aud`` / ``iss`` already failed, so those checks are
    off. A second failure means we do not trust the payload.
    """
    try:
        claims = jwt.decode(
            token,
            public_key,  # type: ignore[arg-type]
            algorithms=["RS256"],
            options={"verify_aud": False, "verify_iss": False, "verify_exp": False},
        )
    except jwt.PyJWTError:
        return "", "", ""
    qencode = claims.get("qencode") or {}
    return (
        str(claims.get("sub") or ""),
        str(claims.get("client_id") or ""),
        str(qencode.get("project_id") or ""),
    )


def idle_grant_result() -> CallToolResult | None:
    """A normal tool result when the access token asks for a fresh login.

    Runs before the tool body and before any portal derive. The text states
    the situation and tells the model not to retry. It is not a tool error:
    the call completes, and ``tools/list`` does not come through here, so the
    client keeps the connector.
    """
    token = get_access_token()
    if token is not None and getattr(token, "reauth_required", False):
        return CallToolResult(
            content=[TextContent(type="text", text=ReauthRequiredError.text)],
        )
    return None


class QencodeTokenVerifier(TokenVerifier):
    async def verify_token(self, token: str) -> AccessToken | None:
        if not token or not token.strip():
            _note_failure(AuthFailure(reason=MISSING_TOKEN))
            return None
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError:
            _note_failure(AuthFailure(reason=BAD_SIGNATURE))
            return None
        if header.get("alg") != "RS256":
            _note_failure(AuthFailure(reason=BAD_SIGNATURE))
            return None
        kid = header.get("kid")
        if not kid:
            _note_failure(AuthFailure(reason=UNKNOWN_SIGNING_KEY))
            return None

        jwks = await _fetch_jwks()
        jwk = _find_jwk(jwks, kid)
        if not jwk:
            jwks = await _fetch_jwks(force=True)
            jwk = _find_jwk(jwks, kid)
        if not jwk:
            _note_failure(AuthFailure(reason=UNKNOWN_SIGNING_KEY))
            return None

        try:
            public_key = jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(jwk))
        except (jwt.PyJWTError, ValueError, TypeError):
            _note_failure(AuthFailure(reason=BAD_SIGNATURE))
            return None
        try:
            claims = jwt.decode(
                token,
                public_key,
                algorithms=["RS256"],
                audience=config.RESOURCE_URL,
                issuer=config.AS_ISSUER,
                leeway=_LEEWAY_SECONDS,
                options={"require": _REQUIRED_CLAIMS},
            )
        except jwt.MissingRequiredClaimError:
            _note_failure(AuthFailure(reason=INVALID_CLAIMS))
            return None
        except jwt.ExpiredSignatureError:
            sub, client_id, project_id = _verified_identity(token, public_key)
            _note_failure(
                AuthFailure(
                    reason=EXPIRED, user_sub=sub, client_id=client_id, project_id=project_id
                )
            )
            return None
        except (jwt.InvalidAudienceError, jwt.InvalidIssuerError):
            sub, client_id, project_id = _verified_identity(token, public_key)
            _note_failure(
                AuthFailure(
                    reason=WRONG_AUDIENCE_OR_ISSUER,
                    user_sub=sub,
                    client_id=client_id,
                    project_id=project_id,
                )
            )
            return None
        except jwt.ImmatureSignatureError:
            # `iat` (or `nbf`) in the future beyond the leeway.
            _note_failure(AuthFailure(reason=INVALID_CLAIMS))
            return None
        except jwt.PyJWTError:
            _note_failure(AuthFailure(reason=BAD_SIGNATURE))
            return None

        if not _claims_shape_ok(claims):
            _note_failure(AuthFailure(reason=INVALID_CLAIMS))
            return None

        _auth_failure.set(None)
        qencode = claims.get("qencode") or {}
        return AccessTokenWithClaims(
            token=token,
            client_id=claims.get("client_id", ""),
            scopes=(claims.get("scope") or "").split(),
            expires_at=claims.get("exp"),
            resource=config.RESOURCE_URL,
            sub=claims.get("sub", ""),
            qencode_project_id=qencode.get("project_id", ""),
            qencode_account_id=qencode.get("account_id", ""),
            reauth_required=_reauth_required(claims),
        )
