"""Shared MCP protocol helpers for L1 tests."""

from __future__ import annotations

from typing import Any

from tests._support.mcp_http import McpStreamableClient, _pick_jsonrpc_result


async def handshake(mcp_client: McpStreamableClient) -> None:
    """Connect to the server the way a real client does before other calls."""
    await mcp_client.initialize()
    await mcp_client.notify_initialized()


async def fetch_tools_list(mcp_client: McpStreamableClient) -> list[dict[str, Any]]:
    """Complete handshake and return ``tools/list`` entries."""
    await handshake(mcp_client)
    response = await mcp_client.request("tools/list", request_id=2)
    assert response.status_code == 200, response.text
    message = _pick_jsonrpc_result(response)
    assert "error" not in message, message
    return message["result"]["tools"]
