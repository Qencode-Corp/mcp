"""Shared MCP protocol helpers for L1 tests."""

from __future__ import annotations

from typing import Any

from tests._support.mcp_http import McpStreamableClient, _pick_jsonrpc_result


async def handshake(
    mcp_client: McpStreamableClient,
    *,
    client_info: dict[str, Any] | None = None,
    user_agent: str | None = None,
) -> None:
    """Connect to the server the way a real client does before other calls.

    ``user_agent`` is what drives host-gated behavior: the server is stateless,
    so ``client_info`` reaches the ``initialize`` request only and is gone by
    the time a tool runs. Pass both to mirror a real host.
    """
    if user_agent is not None:
        mcp_client.set_user_agent(user_agent)
    await mcp_client.initialize(client_info=client_info)
    await mcp_client.notify_initialized()


async def fetch_tools_list(mcp_client: McpStreamableClient) -> list[dict[str, Any]]:
    """Complete handshake and return ``tools/list`` entries."""
    await handshake(mcp_client)
    response = await mcp_client.request("tools/list", request_id=2)
    assert response.status_code == 200, response.text
    message = _pick_jsonrpc_result(response)
    assert "error" not in message, message
    return message["result"]["tools"]


async def fetch_prompts_list(mcp_client: McpStreamableClient) -> list[dict[str, Any]]:
    """Return ``prompts/list`` entries. Caller must already have handshaken."""
    response = await mcp_client.request("prompts/list", request_id=21)
    assert response.status_code == 200, response.text
    message = _pick_jsonrpc_result(response)
    assert "error" not in message, message
    return message["result"]["prompts"]
