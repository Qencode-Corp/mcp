"""L2: portal session bridge cache (TZ connector)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest
import respx

from qencode_mcp import bridge

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _clear_bridge_cache() -> None:
    bridge._session_cache.clear()
    yield
    bridge._session_cache.clear()


@pytest.mark.asyncio
async def test_caches_session_token() -> None:
    import os

    portal = os.environ["PORTAL_DERIVE_URL"]
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        exp = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        return httpx.Response(200, json={"session_token": f"tok-{calls}", "expires_at": exp})

    with respx.mock(assert_all_called=False) as router:
        router.post(portal).mock(side_effect=handler)
        a = await bridge.derive_session_token("u", "p")
        b = await bridge.derive_session_token("u", "p")
    assert a == b == "tok-1"
    assert calls == 1


@pytest.mark.asyncio
async def test_derives_player_license_key() -> None:
    import os

    portal = os.environ["PORTAL_DERIVE_URL"]
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        exp = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        return httpx.Response(
            200,
            json={
                "session_token": f"tok-{calls}",
                "player_license_key": "lic-abc",
                "expires_at": exp,
            },
        )

    with respx.mock(assert_all_called=False) as router:
        router.post(portal).mock(side_effect=handler)
        token = await bridge.derive_session_token("u3", "p3")
        # Shares the cached derive call — no second portal round-trip.
        license_key = await bridge.derive_player_license_key("u3", "p3")
    assert token == "tok-1"
    assert license_key == "lic-abc"
    assert calls == 1


@pytest.mark.asyncio
async def test_player_license_key_absent_is_none() -> None:
    import os

    portal = os.environ["PORTAL_DERIVE_URL"]

    def handler(_request: httpx.Request) -> httpx.Response:
        exp = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        return httpx.Response(200, json={"session_token": "tok", "expires_at": exp})

    with respx.mock(assert_all_called=False) as router:
        router.post(portal).mock(side_effect=handler)
        license_key = await bridge.derive_player_license_key("u4", "p4")
    assert license_key is None


@pytest.mark.asyncio
async def test_refreshes_before_expiry() -> None:
    import os

    portal = os.environ["PORTAL_DERIVE_URL"]
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        exp = (datetime.now(timezone.utc) + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        return httpx.Response(200, json={"session_token": f"tok-{calls}", "expires_at": exp})

    with respx.mock(assert_all_called=False) as router:
        router.post(portal).mock(side_effect=handler)
        await bridge.derive_session_token("u2", "p2")
        key = ("u2", "p2")
        tok, license_key, _ = bridge._session_cache[key]
        bridge._session_cache[key] = (
            tok,
            license_key,
            datetime.now(timezone.utc) - timedelta(seconds=1),
        )
        await bridge.derive_session_token("u2", "p2")
    assert calls == 2


@pytest.mark.asyncio
async def test_read_timeout_becomes_non_empty_bridge_error() -> None:
    """A portal ReadTimeout must not reach the user as an empty message.

    httpx.ReadTimeout.__str__ is empty (the Aug 17 outage shape). The bridge
    must translate it into a BridgeError that names the endpoint, elapsed
    time, and exception type.
    """
    import os
    import re

    from qencode_mcp.errors import BridgeError

    portal = os.environ["PORTAL_DERIVE_URL"]
    with respx.mock(assert_all_called=True) as router:
        router.post(portal).mock(side_effect=httpx.ReadTimeout(""))
        with pytest.raises(BridgeError) as exc:
            await bridge.derive_session_token("u", "p")

    message = str(exc.value)
    assert message, "BridgeError message must be non-empty"
    assert "ReadTimeout" in message
    # QCD-5490: the client-facing text carries no URL; it lives on ``detail``.
    assert portal not in message
    assert portal in exc.value.detail
    assert re.search(r"after \d+\.\d+s", exc.value.detail)
