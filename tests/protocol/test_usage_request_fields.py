"""L1: analytics fields that have to survive the stateless transport.

The unit tests in ``tests/unit/test_usage_instrument.py`` drive the call-tool
wrapper directly, so there is no HTTP request and no bearer token behind it —
they cannot see whether the per-request fields are actually reachable. These
go through the real ASGI transport instead, which is the only place the
statelessness of the transport shows up.
"""

from __future__ import annotations

import pytest

from qencode_mcp.config import config
from qencode_mcp.usage.emitter import UsageEmitter
from qencode_mcp.usage.instrument import set_emitter
from tests._support.auth import mint_access_token
from tests._support.protocol import handshake
from tests.unit._fakes.usage_sink import FakeUsageSink

pytestmark = [pytest.mark.protocol, pytest.mark.asyncio]

_CALL = {"name": "search_qencode_docs", "arguments": {"query": "hls"}}


def _enable_tracking(monkeypatch: pytest.MonkeyPatch) -> None:
    """Turn tracking on AFTER the app lifespan started.

    ``start_usage()`` runs in the lifespan and would build a real ClickHouse
    emitter if tracking were already active, clobbering the fake sink.
    """
    monkeypatch.setattr(config, "USAGE_TRACKING_ENABLED", True)
    monkeypatch.setattr(config, "CLICKHOUSE_DSN", "http://clickhouse.test")
    monkeypatch.setattr(config, "USER_SUB_HASH_SALT", "test-salt")


async def _call_and_collect(mcp_client, monkeypatch, *, calls: int = 1) -> list[dict]:
    _enable_tracking(monkeypatch)
    sink = FakeUsageSink()
    emitter = UsageEmitter(sink, batch_size=10, flush_interval=0.05)
    set_emitter(emitter)
    try:
        for index in range(calls):
            response = await mcp_client.request("tools/call", _CALL, request_id=100 + index)
            assert response.status_code == 200, response.text
        await emitter.aclose()
    finally:
        set_emitter(None)
    return sink.rows


async def test_per_request_fields_recorded_without_a_session(
    mcp_client,
    monkeypatch: pytest.MonkeyPatch,
    protocol_version: str,
) -> None:
    await handshake(mcp_client, user_agent="Claude-User")
    rows = await _call_and_collect(mcp_client, monkeypatch)

    assert len(rows) == 1, rows
    row = rows[0]
    # Repeated by the client in a header on every post-handshake request.
    assert row["protocol_version"] == protocol_version
    # Derived from the bearer token now that no mcp-session-id exists.
    assert row["session_hash"], "session_hash must identify the access token"
    assert row["user_agent_raw"] == "Claude-User"
    # These live only inside `initialize`, which a stateless server does not
    # retain — attribute the client from user_agent_raw instead.
    assert row["client_name"] == ""
    assert row["client_version"] == ""


async def test_session_hash_is_stable_across_calls_on_one_token(
    mcp_client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Retry/loop detection groups on this, so it must not churn per request."""
    await handshake(mcp_client)
    rows = await _call_and_collect(mcp_client, monkeypatch, calls=3)

    hashes = {row["session_hash"] for row in rows}
    assert len(rows) == 3, rows
    assert len(hashes) == 1, f"session_hash changed between calls: {hashes}"


async def test_session_hash_differs_per_caller(
    mcp_client,
    monkeypatch: pytest.MonkeyPatch,
    test_config: dict[str, str],
) -> None:
    """A constant would silently merge every caller into one bucket."""
    await handshake(mcp_client)
    first = await _call_and_collect(mcp_client, monkeypatch)

    mcp_client.set_bearer_token(
        mint_access_token(
            resource_url=test_config["resource_url"],
            as_issuer=test_config["as_issuer"],
            sub="other-user",
        )
    )
    second = await _call_and_collect(mcp_client, monkeypatch)

    assert first[0]["session_hash"] != second[0]["session_hash"]
