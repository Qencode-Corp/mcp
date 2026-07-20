"""L3 smoke — does the QA MCP instance respond at all?

These two checks automate what Jenkins's ``Verifying deployment`` step does
by hand. They exercise the public endpoints only — no Bearer token, no
portal traffic — so they require nothing beyond ``L3_RESOURCE_URL``.

A planned ``test_initialize_with_real_oauth_token_succeeds`` was removed:
the verifier mechanics it would cover are already locked down in L1
(``tests/protocol/test_auth.py`` against a mocked AS), and the one real
risk an HTTP-with-live-token test would catch — auth-qa claim-format
drift — is handled by ``scripts/check_auth_qa_claims.py`` instead. See
``tests/integration/ASSUMPTIONS.md`` for the rationale.
"""

from __future__ import annotations

import httpx
import pytest

from tests.integration._support.env import L3Config

# Two markers on purpose:
#   * ``l3``        — gated off when ``L3_INTEGRATION`` is unset.
#   * ``l3_smoke``  — selectable via ``-m l3_smoke`` so the wrapper
#                     (scripts/integration.py) can run JUST these first
#                     with ``--exitfirst`` and bail the whole suite if
#                     QA is down, before any job-creating test fires.
#                     Phase 2 §"Test categories — Smoke: Suite bails on
#                     first failure" is implemented at the wrapper /
#                     CI layer; in pytest itself the marker is the
#                     selector that makes that two-stage run possible.
pytestmark = [pytest.mark.l3, pytest.mark.l3_smoke]


async def test_jwks_is_public_and_well_formed(l3_config: L3Config) -> None:
    """#1 — JWKS endpoint returns a public JWK set with at least one ES256 key."""
    url = f"{l3_config.resource_url}/.well-known/jwks.json"
    async with httpx.AsyncClient(timeout=10.0) as http:
        resp = await http.get(url)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "keys" in body and isinstance(body["keys"], list) and body["keys"]
    keys = body["keys"]
    es256 = [k for k in keys if k.get("alg") == "ES256" and k.get("kty") == "EC"]
    assert es256, f"expected at least one ES256/EC key, got: {keys}"
    for key in es256:
        assert "x" in key and "y" in key, "EC public key must expose x/y"
        assert "d" not in key, "JWKS must not leak the private key"
        assert key.get("crv") == "P-256"


async def test_unauthenticated_mcp_call_returns_401_with_www_authenticate(
    l3_config: L3Config,
) -> None:
    """#2 — POST /mcp without a Bearer token is rejected with a discoverable challenge."""
    async with httpx.AsyncClient(timeout=10.0) as http:
        resp = await http.post(
            f"{l3_config.resource_url}/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
    assert resp.status_code == 401, resp.text
    challenge = resp.headers.get("www-authenticate") or resp.headers.get(
        "WWW-Authenticate"
    )
    assert challenge, "401 must carry a WWW-Authenticate header"
    assert "Bearer" in challenge
