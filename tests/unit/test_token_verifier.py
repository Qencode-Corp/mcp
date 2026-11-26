"""Bearer verification records a reason and the idle-grant claim."""

from __future__ import annotations

import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from qencode_mcp import auth as auth_mod
from qencode_mcp.auth import (
    BAD_SIGNATURE,
    EXPIRED,
    INVALID_CLAIMS,
    MISSING_TOKEN,
    UNKNOWN_SIGNING_KEY,
    WRONG_AUDIENCE_OR_ISSUER,
    QencodeTokenVerifier,
    take_auth_failure,
)
from tests._support.auth import as_jwks, mint_access_token

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _reset_verifier_state():
    auth_mod._jwks_cache = None
    auth_mod._jwks_expires = 0.0
    auth_mod._auth_failure.set(None)
    yield
    auth_mod._jwks_cache = None
    auth_mod._jwks_expires = 0.0
    auth_mod._auth_failure.set(None)


@pytest.fixture
def jwks(monkeypatch: pytest.MonkeyPatch):
    async def _fetch(force: bool = False) -> dict:  # noqa: ARG001
        return as_jwks()

    monkeypatch.setattr(auth_mod, "_fetch_jwks", _fetch)


def _mint(test_config: dict[str, str], **kwargs: object) -> str:
    return mint_access_token(
        resource_url=test_config["resource_url"],
        as_issuer=test_config["as_issuer"],
        **kwargs,  # type: ignore[arg-type]
    )


@pytest.mark.asyncio
async def test_valid_token_clears_failure_and_reads_reauth(
    jwks, test_config: dict[str, str]
) -> None:
    verifier = QencodeTokenVerifier()
    plain = await verifier.verify_token(_mint(test_config, sub="user_abc"))
    assert plain is not None
    assert plain.reauth_required is False
    assert take_auth_failure() is None

    flagged = await verifier.verify_token(_mint(test_config, reauth_required=True))
    assert flagged is not None and flagged.reauth_required is True

    as_string = await verifier.verify_token(_mint(test_config, reauth_required="true"))
    assert as_string is not None and as_string.reauth_required is True

    nested = await verifier.verify_token(
        _mint(
            test_config,
            extra_claims={
                "qencode": {
                    "project_id": "test-project",
                    "account_id": "test-account",
                    "reauth_required": True,
                }
            },
        )
    )
    assert nested is not None and nested.reauth_required is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kwargs", "reason", "keeps_identity"),
    [
        ({}, None, False),
        ({"expired": True}, EXPIRED, True),
        ({"resource_url": "https://wrong.example"}, WRONG_AUDIENCE_OR_ISSUER, True),
        ({"as_issuer": "https://wrong.example"}, WRONG_AUDIENCE_OR_ISSUER, True),
        ({"kid": "no-such-key"}, UNKNOWN_SIGNING_KEY, False),
    ],
)
async def test_verify_records_reason_without_keeping_the_token(
    jwks,
    test_config: dict[str, str],
    kwargs: dict,
    reason: str | None,
    keeps_identity: bool,
) -> None:
    if not kwargs:
        token = ""
        reason = MISSING_TOKEN
    else:
        mint_kwargs = {
            "resource_url": test_config["resource_url"],
            "as_issuer": test_config["as_issuer"],
            "sub": "user_abc",
        }
        mint_kwargs.update(kwargs)
        token = mint_access_token(**mint_kwargs)  # type: ignore[arg-type]
    failure_token = token
    result = await QencodeTokenVerifier().verify_token(token)
    assert result is None
    failure = take_auth_failure()
    assert failure is not None
    assert failure.reason == reason
    blob = f"{failure.user_sub} {failure.client_id} {failure.project_id}"
    if failure_token:
        assert failure_token not in blob
    if keeps_identity:
        assert failure.user_sub == "user_abc"
        assert failure.client_id == "test-mcp-client"
        assert failure.project_id == "test-project"
    else:
        assert failure.user_sub == ""
        assert failure.client_id == ""


@pytest.mark.asyncio
async def test_bad_signature_and_wrong_alg(jwks, test_config: dict[str, str]) -> None:
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    bad_sig = _mint(test_config, private_key=other)
    malformed = "not-a-jwt"
    wrong_alg = _mint(test_config, algorithm="HS256", private_key="not-the-as-key-32b-minimum!!")
    verifier = QencodeTokenVerifier()
    for token in (bad_sig, malformed, wrong_alg):
        assert await verifier.verify_token(token) is None
        failure = take_auth_failure()
        assert failure is not None
        assert failure.reason == BAD_SIGNATURE
        assert failure.user_sub == ""
        assert token not in f"{failure.user_sub}{failure.client_id}{failure.project_id}"


# --- QCD-5446: required claims, lifetime cap, JWK use/alg ------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("claim", ["exp", "iat", "sub", "aud", "iss"])
async def test_missing_required_claim_is_rejected(
    jwks, test_config: dict[str, str], claim: str
) -> None:
    token = _mint(test_config, drop_claims=(claim,))
    assert await QencodeTokenVerifier().verify_token(token) is None
    failure = take_auth_failure()
    assert failure is not None and failure.reason == INVALID_CLAIMS
    assert failure.user_sub == ""


@pytest.mark.asyncio
async def test_empty_sub_is_rejected(jwks, test_config: dict[str, str]) -> None:
    assert await QencodeTokenVerifier().verify_token(_mint(test_config, sub="")) is None
    assert take_auth_failure().reason == INVALID_CLAIMS


@pytest.mark.asyncio
async def test_iat_in_the_future_is_rejected(jwks, test_config: dict[str, str]) -> None:
    now = int(time.time())
    token = _mint(test_config, extra_claims={"iat": now + 600, "exp": now + 3600})
    assert await QencodeTokenVerifier().verify_token(token) is None
    assert take_auth_failure().reason == INVALID_CLAIMS


@pytest.mark.asyncio
async def test_small_clock_skew_is_tolerated(jwks, test_config: dict[str, str]) -> None:
    now = int(time.time())
    token = _mint(test_config, extra_claims={"iat": now + 10, "exp": now + 3600})
    assert await QencodeTokenVerifier().verify_token(token) is not None


@pytest.mark.asyncio
async def test_lifetime_above_cap_is_rejected(jwks, test_config: dict[str, str]) -> None:
    token = _mint(test_config, ttl_seconds=auth_mod._MAX_TOKEN_LIFETIME_SECONDS + 60)
    assert await QencodeTokenVerifier().verify_token(token) is None
    assert take_auth_failure().reason == INVALID_CLAIMS


@pytest.mark.asyncio
async def test_lifetime_at_cap_is_accepted(jwks, test_config: dict[str, str]) -> None:
    token = _mint(test_config, ttl_seconds=auth_mod._MAX_TOKEN_LIFETIME_SECONDS)
    assert await QencodeTokenVerifier().verify_token(token) is not None


@pytest.mark.asyncio
async def test_alg_none_is_rejected(jwks, test_config: dict[str, str]) -> None:
    unsigned = jwt.encode(
        jwt.decode(_mint(test_config), options={"verify_signature": False}),
        None,
        algorithm="none",
        headers={"kid": as_jwks()["keys"][0]["kid"]},
    )
    assert await QencodeTokenVerifier().verify_token(unsigned) is None
    assert take_auth_failure().reason == BAD_SIGNATURE


def _rsa_jwk(**overrides: object) -> dict:
    jwk = dict(as_jwks()["keys"][0])
    jwk.update(overrides)
    return jwk


@pytest.mark.parametrize(
    "jwk, found",
    [
        (_rsa_jwk(), True),
        ({k: v for k, v in _rsa_jwk().items() if k not in ("use", "alg")}, True),
        (_rsa_jwk(use="enc"), False),
        (_rsa_jwk(alg="RS512"), False),
        (_rsa_jwk(alg="HS256"), False),
        ({"kty": "oct", "kid": "test-as-rs256", "k": "c2VjcmV0", "alg": "HS256"}, False),
        ({"kty": "oct", "kid": "test-as-rs256", "k": "c2VjcmV0"}, False),
        (
            {"kty": "EC", "kid": "test-as-rs256", "crv": "P-256", "x": "AA", "y": "AA"},
            False,
        ),
    ],
)
def test_find_jwk_checks_use_alg_and_kty(jwk: dict, found: bool) -> None:
    assert (auth_mod._find_jwk({"keys": [jwk]}, "test-as-rs256") is not None) is found


def test_find_jwk_skips_wrong_key_and_finds_signing_key_with_same_kid() -> None:
    enc = _rsa_jwk(use="enc")
    sig = _rsa_jwk()
    assert auth_mod._find_jwk({"keys": [enc, sig]}, "test-as-rs256") is sig


@pytest.mark.asyncio
async def test_token_rejected_when_only_matching_jwk_is_oct(
    monkeypatch: pytest.MonkeyPatch, test_config: dict[str, str]
) -> None:
    async def _fetch(force: bool = False) -> dict:  # noqa: ARG001
        return {"keys": [{"kty": "oct", "kid": "test-as-rs256", "k": "c2VjcmV0"}]}

    monkeypatch.setattr(auth_mod, "_fetch_jwks", _fetch)
    assert await QencodeTokenVerifier().verify_token(_mint(test_config)) is None
    assert take_auth_failure().reason == UNKNOWN_SIGNING_KEY
