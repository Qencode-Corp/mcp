"""L1: initialize, capabilities, session teardown."""

from __future__ import annotations

import pytest

from tests._support.jsonrpc import single_jsonrpc_message
from tests._support.mcp_http import McpStreamableClient, mcp_post_headers, post_mcp_raw
from tests._support.protocol import handshake

pytestmark = [pytest.mark.protocol, pytest.mark.asyncio]

# Capabilities we actually implement — declaring others without backing impl is a known MCP bug.
EXPECTED_SERVER_CAPABILITIES = {
    "experimental": {},
    "prompts": {"listChanged": False},
    "resources": {"subscribe": False, "listChanged": False},
    "tools": {"listChanged": False},
}


async def test_initialize_and_capabilities(mcp_client: McpStreamableClient) -> None:
    result = await mcp_client.initialize()
    assert result["protocolVersion"] == mcp_client.negotiated_protocol_version
    assert result["serverInfo"]["name"] == "qencode"
    assert result["capabilities"] == EXPECTED_SERVER_CAPABILITIES
    assert mcp_client.session_id


async def test_notifications_initialized_accepted(mcp_client: McpStreamableClient) -> None:
    await mcp_client.initialize()
    assert (await mcp_client.notify_initialized()).status_code in {200, 202}


async def test_request_before_initialize_rejected(
    mcp_asgi_app,
    bearer_token: str,
    test_config: dict[str, str],
) -> None:
    """Per MCP spec, non-initialize requests without a session id must fail."""
    base = test_config["resource_url"]
    async with __import__("httpx").AsyncClient(
        transport=__import__("httpx").ASGITransport(app=mcp_asgi_app),
        base_url=base,
    ) as http:
        response = await post_mcp_raw(
            http,
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers=mcp_post_headers(base, bearer_token=bearer_token),
        )
    assert response.status_code == 400


async def test_delete_terminates_session(mcp_client: McpStreamableClient) -> None:
    await handshake(mcp_client)
    assert (await mcp_client.delete()).status_code == 200
    response = await mcp_client.request("ping", request_id=1)
    assert response.status_code == 404
    assert "error" in single_jsonrpc_message(response)
