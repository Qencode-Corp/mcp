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
        tok, _ = bridge._session_cache[key]
        bridge._session_cache[key] = (tok, datetime.now(timezone.utc) - timedelta(seconds=1))
        await bridge.derive_session_token("u2", "p2")
    assert calls == 2
