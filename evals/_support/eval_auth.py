"""Shared test Authorization Server key for multi-process L4 runs.

``serve_fake_stack.py`` and ``mint_eval_bearer_token()`` must sign/verify the
same RS256 keypair. ``tests._support.auth`` generates a fresh key per process,
so HTTP from the runner to a subprocess stack would always 401 without this.
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

EVALS_DIR = Path(__file__).resolve().parents[1]
SHARED_AS_PEM_PATH = EVALS_DIR / ".eval_as_rsa.pem"
SHARED_AS_KID = "eval-as-rs256"
DEFAULT_AS_JWKS_PATH = "/eval/as-jwks"


@lru_cache(maxsize=1)
def _load_or_create_private_pem() -> str:
    if SHARED_AS_PEM_PATH.is_file():
        return SHARED_AS_PEM_PATH.read_text(encoding="utf-8")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()
    SHARED_AS_PEM_PATH.write_text(pem, encoding="utf-8")
    return pem


def jwks_document() -> dict[str, object]:
    pem = _load_or_create_private_pem()
    private_key = serialization.load_pem_private_key(pem.encode(), password=None)
    public = private_key.public_key()
    jwk = json.loads(RSAAlgorithm.to_jwk(public))
    jwk.update({"kid": SHARED_AS_KID, "alg": "RS256", "use": "sig"})
    return {"keys": [jwk]}


def configure_shared_eval_as(*, stack_url: str = "http://127.0.0.1:8080") -> str:
    """Point ``AS_JWKS_URL`` at the fake stack and ensure shared PEM exists."""
    _load_or_create_private_pem()
    jwks_url = f"{stack_url.rstrip('/')}{DEFAULT_AS_JWKS_PATH}"
    os.environ["AS_JWKS_URL"] = jwks_url
    try:
        from qencode_mcp.config import config

        config.AS_JWKS_URL = jwks_url
    except ImportError:
        pass
    return jwks_url


def mint_shared_bearer_token(
    *,
    resource_url: str,
    as_issuer: str,
    sub: str = "test-user",
    project_id: str = "test-project",
    account_id: str = "test-account",
    scopes: list[str] | None = None,
    ttl_seconds: int = 3600,
) -> str:
    import time

    pem = _load_or_create_private_pem()
    now = int(time.time())
    claims = {
        "iss": as_issuer,
        "aud": resource_url,
        "sub": sub,
        "scope": " ".join(scopes or ["transcoding:read", "transcoding:write"]),
        "exp": now + ttl_seconds,
        "iat": now,
        "client_id": "test-mcp-client",
        "qencode": {"project_id": project_id, "account_id": account_id},
    }
    return jwt.encode(
        claims,
        pem,
        algorithm="RS256",
        headers={"kid": SHARED_AS_KID},
    )
