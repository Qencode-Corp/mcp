import asyncio
import json
import time

import httpx
import jwt
from mcp.server.auth.provider import AccessToken, TokenVerifier

from .config import config


class AccessTokenWithClaims(AccessToken):
    sub: str
    qencode_project_id: str
    qencode_account_id: str


_jwks_cache: dict | None = None
_jwks_expires: float = 0.0
_jwks_lock = asyncio.Lock()
_JWKS_TTL = 300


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
    for k in jwks.get("keys", []):
        if k.get("kid") == kid:
            return k
    return None


class QencodeTokenVerifier(TokenVerifier):
    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError:
            return None
        if header.get("alg") != "RS256":
            return None
        kid = header.get("kid")
        if not kid:
            return None

        jwks = await _fetch_jwks()
        jwk = _find_jwk(jwks, kid)
        if not jwk:
            jwks = await _fetch_jwks(force=True)
            jwk = _find_jwk(jwks, kid)
        if not jwk:
            return None

        public_key = jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(jwk))
        try:
            claims = jwt.decode(
                token,
                public_key,
                algorithms=["RS256"],
                audience=config.RESOURCE_URL,
                issuer=config.AS_ISSUER,
            )
        except jwt.PyJWTError:
            return None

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
        )
