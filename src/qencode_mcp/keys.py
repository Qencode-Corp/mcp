import base64
import json
from hashlib import sha256

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec


def _b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def _jwk_thumbprint(jwk: dict) -> str:
    canonical = json.dumps(
        {k: jwk[k] for k in sorted(jwk) if k in {"crv", "kty", "x", "y"}},
        separators=(",", ":"),
    )
    return _b64u(sha256(canonical.encode("utf-8")).digest())


def load_signing_key(pem: str) -> tuple[str, str, dict]:
    """Returns (kid, pem, public_jwk) for an ES256 private key in PEM form."""
    private = serialization.load_pem_private_key(pem.encode("utf-8"), password=None)
    if not isinstance(private, ec.EllipticCurvePrivateKey) or private.curve.name != "secp256r1":
        raise RuntimeError("expected an ES256 (P-256) private key")
    pn = private.public_key().public_numbers()
    jwk = {
        "kty": "EC",
        "crv": "P-256",
        "x": _b64u(pn.x.to_bytes(32, "big")),
        "y": _b64u(pn.y.to_bytes(32, "big")),
        "alg": "ES256",
        "use": "sig",
    }
    jwk["kid"] = _jwk_thumbprint(jwk)
    return jwk["kid"], pem, jwk


def generate_es256_keypair() -> tuple[str, dict]:
    """Generates a fresh ES256 keypair; returns (private_pem, public_jwk)."""
    private = ec.generate_private_key(ec.SECP256R1())
    pem = private.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")
    _kid, _, jwk = load_signing_key(pem)
    return pem, jwk
