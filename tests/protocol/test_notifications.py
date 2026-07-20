"""L1: notification semantics.

TZ contract:
- If progress is emitted: progressToken echoes; cancellation stops work.
- If listChanged claimed for tools: dynamic change triggers a notification.

The current server emits no progress and does not claim listChanged — so the
test ensures the capabilities don't lie (negative invariant) and that
notifications/cancelled is accepted without crashing the wire.
"""

from __future__ import annotations

import pytest

from tests._support.jsonrpc import jsonrpc_messages
from tests._support.protocol import handshake

pytestmark = [pytest.mark.protocol, pytest.mark.asyncio]


async def test_capabilities_do_not_claim_unimplemented_notifications(mcp_client) -> None:
    """Capabilities must reflect what we actually implement (per TZ)."""
    result = await mcp_client.initialize()
    caps = result["capabilities"]
    assert caps["tools"].get("listChanged") is False
    assert caps["resources"].get("listChanged") is False
    assert caps["prompts"].get("listChanged") is False
    assert "progress" not in caps  # we don't emit progress notifications


async def test_cancellation_notification_accepted(mcp_client) -> None:
    """notifications/cancelled with a request id is a no-op on this server, must not crash."""
    await handshake(mcp_client)
    response = await mcp_client.post_json(
        {
            "jsonrpc": "2.0",
            "method": "notifications/cancelled",
            "params": {"requestId": 9999, "reason": "client cancelled"},
        },
    )
    assert response.status_code == 202
    assert jsonrpc_messages(response) == []
