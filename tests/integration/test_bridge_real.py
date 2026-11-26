"""L3 bridge — real portal-qa accepts (and rejects) our ES256 JWTs.

Maps to L2 error-mapping table rows that originate at the portal,
not at api-qa:

* HTTP 400 (validation) — malformed user_sub: ``test_invalid_user_sub_*``.
* HTTP 403 (insufficient permission) / HTTP 404 (not found) — project
  that doesn't belong to the caller's organization:
  ``test_project_mismatch_*``.

See ``tests/integration/ASSUMPTIONS.md`` §"Portal /internal/mcp/..."
for the exact contract these tests pin.
"""

from __future__ import annotations

import pytest

from qencode_mcp import bridge
from tests.integration._support.env import L3Config

pytestmark = pytest.mark.l3


async def test_derive_session_token_real_portal(l3_config: L3Config) -> None:
    """#4 — our signed JWT is accepted and portal returns a usable session token."""
    bridge._session_cache.clear()
    token = await bridge.derive_session_token(l3_config.user_sub, l3_config.project_id)
    assert isinstance(token, str) and token
    # Sanity: session tokens from Qencode are non-trivial opaque strings.
    assert len(token) >= 16, f"suspiciously short session token: {token!r}"


async def test_derive_returns_player_license_key(l3_config: L3Config) -> None:
    """Player contract — portal derive must return a usable per-user player key.

    The inline player widget (``open_player``) prefers the per-user
    ``player_license_key`` the portal mints alongside the session token (§6.2
    derive response). A missing key degrades to the shared
    ``QENCODE_PLAYER_LICENSE_KEY``, so playback keeps working — which is
    exactly why this canary exists: without it, a portal that silently stops
    minting per-user keys would go unnoticed behind the fallback.
    """
    bridge._session_cache.clear()
    key = await bridge.derive_player_license_key(
        l3_config.user_sub, l3_config.project_id
    )
    assert isinstance(key, str) and key, (
        "portal /internal/mcp/derive-session-token returned no non-empty "
        f"player_license_key for the seeded tenant (user_sub={l3_config.user_sub!r}, "
        f"project_id={l3_config.project_id!r}). The chat player still runs on the "
        "shared fallback key, so this is silent in a live chat — check that the "
        "portal populates `player_license_key` in the derive response for this project."
    )


async def test_session_token_cache_reuses_until_expiry(l3_config: L3Config) -> None:
    """#5 — second call within TTL must not round-trip portal again."""
    bridge._session_cache.clear()
    first = await bridge.derive_session_token(
        l3_config.user_sub, l3_config.project_id
    )
    second = await bridge.derive_session_token(
        l3_config.user_sub, l3_config.project_id
    )
    assert first == second, "expected cached token within TTL"


async def test_invalid_user_sub_returns_explicit_error(l3_config: L3Config) -> None:
    """#6 — portal must reject a syntactically wrong user_sub with the specific 400.

    The match is deliberately narrow: previously we accepted any
    ``"derive-session-token failed"`` RuntimeError, which silently
    masked a server-side regression where *every* JWT was being
    refused with 401 ``alg not allowed`` (the negative-path test
    still passed because it only checked that *something* failed).
    Tighten this so a future regression in portal-qa JWT validation
    can't hide behind this case.

    A restricted CI signing key returns 403 "CI key is not allowed" for
    other tenants before the user_sub format is checked. That case is
    accepted only with that exact text.
    """
    bridge._session_cache.clear()
    bogus = "l3-definitely-not-a-real-user-zzzzz"
    with pytest.raises(RuntimeError) as exc_info:
        await bridge.derive_session_token(bogus, l3_config.project_id)

    # The portal body lives on ``detail`` (QCD-5490); ``str()`` is client-safe.
    assert "derive-session-token failed" in str(exc_info.value), str(exc_info.value)
    msg = exc_info.value.detail
    if "failed: 403 " in msg and "CI key is not allowed" in msg:
        return
    assert "400" in msg, (
        f"expected portal to reject malformed user_sub with 400, got: {msg}. "
        "If this is 401 'alg not allowed', portal-qa's JWT validation is "
        "broken — every legitimate JWT will be rejected too. See "
        "tests/integration/ASSUMPTIONS.md (portal contract)."
    )
    assert "malformed user_sub" in msg or "user_sub" in msg, (
        f"unexpected portal error body for malformed user_sub: {msg}"
    )


async def test_project_mismatch_rejected_with_403_or_404(
    l3_config: L3Config,
) -> None:
    """L2-row HTTP 403/404 — portal rejects a project_id not owned by the user.

    Per ``ASSUMPTIONS.md``:

        Project must belong to the same ``organization_id`` as the user,
        otherwise 403 "user does not have access to project".

    We pass a syntactically valid but non-existent project_id. Portal
    answers 403 (if it finds the project but it's in another org) or
    404 (if no such project exists at all). Either is the spec-correct
    answer; we assert one of them and that the error message is shaped
    enough for the operator to diagnose.

    Critically does NOT accept any 4xx — the previous version of this
    family of tests accepted "anything failed" and silently passed
    through a real regression where portal was returning 401 on every
    request. Tight assertion catches that class of bug.
    """
    bridge._session_cache.clear()
    bogus_project = "00000000-0000-0000-0000-000000000000"
    with pytest.raises(RuntimeError) as exc_info:
        await bridge.derive_session_token(l3_config.user_sub, bogus_project)

    msg = str(exc_info.value)
    assert "derive-session-token failed" in msg, msg
    assert ("403" in msg) or ("404" in msg), (
        f"expected portal to reject unknown project with 403 or 404, got: {msg}. "
        f"If this is 401 'alg not allowed' or 500, that's a portal regression — "
        f"see ASSUMPTIONS.md (portal contract)."
    )
    # Body should mention project / access in some form so an operator
    # reading the CI log knows immediately what failed. Don't over-tighten
    # the wording: portal owns this string and may rephrase it.
    assert any(
        token in msg.lower() for token in ("project", "access", "not found", "permission")
    ), f"portal error body for unknown project lacks expected keywords: {msg}"
