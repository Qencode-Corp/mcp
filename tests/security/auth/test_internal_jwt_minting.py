"""MCP04 / MCP08: hygiene of the RS→portal internal JWT (the deputy credential).

``bridge._mint_internal_jwt`` signs the short-lived ES256 JWT the RS
presents to the portal's ``/internal/mcp/derive-session-token``
endpoint. That JWT is the RS's *identity* to the portal: anyone who can
mint one the portal accepts can derive a real Qencode session token for
any ``(user_sub, project_id)`` the backend owner-check still permits.
The signing key (``MCP_RS_PRIVATE_KEY_PEM``) is therefore the
highest-value asset in the connector — THREAT_MODEL.md §1 A1.

These tests pin the *minting invariants* so a future refactor cannot
silently weaken the credential. They mirror, on the producing side,
the portal-side validations specified in ``docs/oauth-spec.md §6.2.2``:

  * short, capped lifetime (``exp - iat`` ≤ 60 s)  — portal rejects > 120 s
  * exact audience binding (``aud`` == PORTAL_DERIVE_URL, not wildcard)
  * ``iss`` == our resource URL
  * ``purpose`` == "derive_session_token"
  * ``mcp_user_sub`` carries the caller identity (confused-deputy guard)
  * a fresh, high-entropy ``jti`` per mint (portal replay defence)
  * ES256 header with the published ``kid`` (no alg-confusion / none-alg)

What these tests do NOT cover: the portal-side enforcement of the above
(replay cache, owner-check, clock skew) — that lives in the portal and
is out of scope for this repo (THREAT_MODEL.md §4). We only pin that the
token we *emit* is well-formed and minimally scoped.

Why no separate MCP04 (per-request re-validation) or MCP07 (scope)
tests live here: both are already pinned at L1
(``tests/protocol/test_auth.py``) and L2
(``tests/unit/test_tool_scopes.py``) — duplicating them at L5 adds
relabelling, not coverage. MCP08 confused-deputy at the *backend* is
mitigated server-side (project owner check); the only confused-deputy
surface on our side is the ``mcp_user_sub`` binding, pinned below.
"""

from __future__ import annotations

import json
import time

import jwt
import pytest
from jwt.algorithms import ECAlgorithm

from qencode_mcp import bridge
from qencode_mcp.config import config

pytestmark = pytest.mark.security

# Lifetime ceiling we enforce on our side. The portal independently caps
# at 120 s (oauth-spec §6.2.2 step 7); we mint at 60 s and must never
# drift above it. Tightening below 60 s is fine and must not fail here.
_MAX_LIFETIME_S = 60


def _public_key() -> object:
    """The ES256 verifying key, taken from the RS's *published* JWKS.

    Verifying against ``public_jwk()`` (what we serve at
    ``/.well-known/jwks.json``) — not the private key directly — proves
    the published key actually matches the signing key, which is what
    the portal will use.
    """
    return ECAlgorithm.from_jwk(json.dumps(bridge.public_jwk()))


def _decode(token: str) -> dict:
    return jwt.decode(
        token,
        _public_key(),
        algorithms=["ES256"],
        audience=config.PORTAL_DERIVE_URL,
        issuer=config.RESOURCE_URL,
    )


def test_minted_jwt_verifies_against_published_jwks() -> None:
    """The token validates with the public key we publish — no raise."""
    claims = _decode(bridge._mint_internal_jwt("user_abc"))
    assert claims["mcp_user_sub"] == "user_abc"


def test_header_is_es256_with_published_kid() -> None:
    """Header pins alg=ES256 (no alg-confusion / 'none') and the JWKS kid."""
    header = jwt.get_unverified_header(bridge._mint_internal_jwt("user_abc"))
    assert header["alg"] == "ES256", (
        f"internal JWT alg is {header.get('alg')!r}; MUST be ES256 — a 'none' "
        f"or HS* alg would let anyone forge the deputy credential."
    )
    assert header.get("kid") == bridge.public_jwk()["kid"], (
        "JOSE 'kid' does not match the published JWKS thumbprint; the portal "
        "would fail to resolve the verifying key."
    )


def test_audience_bound_exactly_to_portal_derive_url() -> None:
    """`aud` must be the portal endpoint exactly — not a wildcard / prefix.

    Audience binding is what stops a captured token from being replayed
    against a *different* endpoint. We prove it positively (decoding with
    the right audience works) and negatively (a different audience is
    rejected by the validator).
    """
    token = bridge._mint_internal_jwt("user_abc")
    # Positive: correct audience verifies.
    assert _decode(token)["aud"] == config.PORTAL_DERIVE_URL
    # Negative: any other audience is refused.
    with pytest.raises(jwt.InvalidAudienceError):
        jwt.decode(
            token,
            _public_key(),
            algorithms=["ES256"],
            audience="https://attacker.example/derive",
            issuer=config.RESOURCE_URL,
        )


def test_issuer_is_resource_url() -> None:
    claims = _decode(bridge._mint_internal_jwt("user_abc"))
    assert claims["iss"] == config.RESOURCE_URL


def test_lifetime_is_capped() -> None:
    """`exp - iat` must be a short, positive window (≤ 60 s)."""
    claims = _decode(bridge._mint_internal_jwt("user_abc"))
    lifetime = claims["exp"] - claims["iat"]
    assert 0 < lifetime <= _MAX_LIFETIME_S, (
        f"internal JWT lifetime is {lifetime}s; MUST be in (0, {_MAX_LIFETIME_S}]. "
        f"A long-lived deputy token widens the replay window — the portal caps "
        f"at 120s but our side must not drift up to meet it."
    )


def test_not_expired_on_mint() -> None:
    """`exp` is in the future at mint time (a freshly minted token is usable)."""
    claims = _decode(bridge._mint_internal_jwt("user_abc"))
    assert claims["exp"] > time.time()


def test_purpose_claim_present() -> None:
    """`purpose` pins what the token may be used for (defence in depth)."""
    claims = _decode(bridge._mint_internal_jwt("user_abc"))
    assert claims["purpose"] == "derive_session_token"


def test_user_sub_is_bound_to_the_token() -> None:
    """`mcp_user_sub` carries the *caller's* identity — confused-deputy guard.

    The portal cross-checks ``body.user_sub == claim.mcp_user_sub``
    (oauth-spec §6.2.2 step 10). If minting dropped or hard-coded this
    claim, that check would be defeated. Pin that it echoes the argument.
    """
    claims = _decode(bridge._mint_internal_jwt("user_distinct_xyz"))
    assert claims["mcp_user_sub"] == "user_distinct_xyz"


def test_instance_id_present() -> None:
    """`mcp_instance_id` is emitted for portal-side audit logging."""
    claims = _decode(bridge._mint_internal_jwt("user_abc"))
    assert claims["mcp_instance_id"] == config.MCP_INSTANCE_ID


def test_jti_is_unique_per_mint() -> None:
    """Each mint gets a fresh `jti` so the portal's replay cache works.

    A static or missing ``jti`` would make every token a replay of the
    last — the portal's one-time check (oauth-spec §6.2.2 step 8) would
    either reject all-but-the-first or be useless.
    """
    jtis = {_decode(bridge._mint_internal_jwt("user_abc"))["jti"] for _ in range(5)}
    assert len(jtis) == 5, f"jti collided across mints: {jtis}"


def test_jti_has_entropy() -> None:
    """`jti` is long enough to be unguessable (secrets.token_urlsafe(16))."""
    jti = _decode(bridge._mint_internal_jwt("user_abc"))["jti"]
    assert isinstance(jti, str) and len(jti) >= 16, (
        f"jti is {jti!r}; too short to resist guessing. Expected a "
        f"token_urlsafe(16)-sized value (~22 chars)."
    )


# ---------------------------------------------------------------------------
# Media Storage bridge JWT (``bridge._mint_storage_jwt``)
# ---------------------------------------------------------------------------
#
# The storage endpoint gets its own deputy credential; it MUST be minted with
# the same hygiene as the session-token one, differing ONLY in ``aud`` (the
# storage endpoint) and ``purpose`` (``derive_storage_access``). A weaker
# storage mint would be the soft underbelly of the two-hop bridge, so pin the
# same invariant matrix here.


def _decode_storage(token: str) -> dict:
    return jwt.decode(
        token,
        _public_key(),
        algorithms=["ES256"],
        audience=config.PORTAL_STORAGE_DERIVE_URL,
        issuer=config.RESOURCE_URL,
    )


def test_storage_jwt_verifies_against_published_jwks() -> None:
    claims = _decode_storage(bridge._mint_storage_jwt("user_abc"))
    assert claims["mcp_user_sub"] == "user_abc"


def test_storage_jwt_header_is_es256_with_published_kid() -> None:
    header = jwt.get_unverified_header(bridge._mint_storage_jwt("user_abc"))
    assert header["alg"] == "ES256", f"storage JWT alg is {header.get('alg')!r}; MUST be ES256."
    assert header.get("kid") == bridge.public_jwk()["kid"]


def test_storage_jwt_audience_bound_to_storage_endpoint() -> None:
    """`aud` is the storage endpoint exactly — and NOT the session-token one.

    A storage token must not be replayable against ``derive-session-token``
    (and vice versa): distinct audiences + distinct ``purpose`` give two
    independent bindings on top of the portal's ``jti`` replay guard.
    """
    token = bridge._mint_storage_jwt("user_abc")
    assert _decode_storage(token)["aud"] == config.PORTAL_STORAGE_DERIVE_URL
    with pytest.raises(jwt.InvalidAudienceError):
        jwt.decode(
            token,
            _public_key(),
            algorithms=["ES256"],
            audience=config.PORTAL_DERIVE_URL,
            issuer=config.RESOURCE_URL,
        )


def test_storage_jwt_purpose_is_derive_storage_access() -> None:
    claims = _decode_storage(bridge._mint_storage_jwt("user_abc"))
    assert claims["purpose"] == "derive_storage_access"


def test_storage_jwt_issuer_and_lifetime() -> None:
    claims = _decode_storage(bridge._mint_storage_jwt("user_abc"))
    assert claims["iss"] == config.RESOURCE_URL
    lifetime = claims["exp"] - claims["iat"]
    assert 0 < lifetime <= _MAX_LIFETIME_S


def test_storage_jwt_user_sub_bound_and_jti_unique() -> None:
    claims = _decode_storage(bridge._mint_storage_jwt("user_distinct_xyz"))
    assert claims["mcp_user_sub"] == "user_distinct_xyz"
    assert claims["mcp_instance_id"] == config.MCP_INSTANCE_ID
    assert isinstance(claims["jti"], str) and len(claims["jti"]) >= 16
    jtis = {_decode_storage(bridge._mint_storage_jwt("u"))["jti"] for _ in range(5)}
    assert len(jtis) == 5, f"storage jti collided across mints: {jtis}"
