"""Mint RS256 access tokens for the mocked Authorization Server (client → MCP RS).

This module's RSA keypair is **only** the test AS. It is unrelated to
``MCP_RS_PRIVATE_KEY_PEM`` (ES256 portal-bridge key set in ``env.install_test_env``).
Production uses the same split: AS issues RS256 bearer tokens; the MCP process signs
ES256 JWTs to ``PORTAL_DERIVE_URL`` via ``bridge._mint_internal_jwt``.
"""

from __future__ import annotations

import json
import time
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

# Generated once per process; ``as_jwks()`` exposes the public half.
_as_private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_as_kid = "test-as-rs256"


def as_jwks() -> dict[str, Any]:
    """JWKS document served by the mocked Authorization Server."""
    public = _as_private_key.public_key()
    jwk = json.loads(RSAAlgorithm.to_jwk(public))
    jwk.update({"kid": _as_kid, "alg": "RS256", "use": "sig"})
    return {"keys": [jwk]}


def mint_access_token(
    *,
    resource_url: str,
    as_issuer: str,
    sub: str = "test-user",
    project_id: str = "test-project",
    account_id: str = "test-account",
    scopes: list[str] | None = None,
    ttl_seconds: int = 3600,
    expired: bool = False,
    reauth_required: bool | str | int | None = None,
    extra_claims: dict[str, Any] | None = None,
    kid: str | None = None,
    private_key: Any | None = None,
    algorithm: str = "RS256",
    drop_claims: tuple[str, ...] = (),
) -> str:
    """Build a Bearer token accepted by ``QencodeTokenVerifier`` in tests."""
    now = int(time.time())
    scope = scopes or ["transcoding:read", "transcoding:write"]
    if expired:
        exp = now - 60
        iat = now - 120
    else:
        exp = now + ttl_seconds
        iat = now
    claims = {
        "iss": as_issuer,
        "aud": resource_url,
        "sub": sub,
        "scope": " ".join(scope),
        "exp": exp,
        "iat": iat,
        "client_id": "test-mcp-client",
        "qencode": {
            "project_id": project_id,
            "account_id": account_id,
        },
    }
    if reauth_required is not None:
        claims["reauth_required"] = reauth_required
    if extra_claims:
        claims.update(extra_claims)
    for name in drop_claims:
        claims.pop(name, None)
    signing_key = private_key or _as_private_key
    if algorithm == "RS256" and private_key is None:
        pem = _as_private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        signing_key = pem
    elif algorithm == "RS256" and hasattr(signing_key, "private_bytes"):
        signing_key = signing_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
    return jwt.encode(
        claims,
        signing_key,
        algorithm=algorithm,
        headers={"kid": kid or _as_kid},
    )
