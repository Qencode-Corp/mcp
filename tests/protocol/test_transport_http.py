"""L1: streamable-HTTP transport (Accept, Content-Type, Origin, session id, GET SSE)."""

from __future__ import annotations

import pytest

from tests._support.mcp_http import make_asgi_http_client, mcp_post_headers, post_mcp_raw
from tests._support.protocol import handshake

pytestmark = [pytest.mark.protocol, pytest.mark.asyncio]

_INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "t", "version": "0"},
    },
}


async def test_post_requires_dual_accept(mcp_asgi_app, bearer_token, test_config) -> None:
    base = test_config["resource_url"]
    headers = mcp_post_headers(base, bearer_token=bearer_token)
    headers["Accept"] = "application/json"
    async with make_asgi_http_client(mcp_asgi_app, base) as http:
        assert (await post_mcp_raw(http, _INIT, headers=headers)).status_code == 406


async def test_post_requires_json_content_type(mcp_asgi_app, bearer_token, test_config) -> None:
    base = test_config["resource_url"]
    headers = mcp_post_headers(base, bearer_token=bearer_token)
    headers["Content-Type"] = "text/plain"
    async with make_asgi_http_client(mcp_asgi_app, base) as http:
        response = await post_mcp_raw(http, _INIT, headers=headers)
    assert response.status_code in {400, 415}


async def test_invalid_origin_rejected(mcp_asgi_app, bearer_token, test_config) -> None:
    headers = mcp_post_headers(test_config["resource_url"], bearer_token=bearer_token)
    headers["Origin"] = "https://evil.example"
    async with make_asgi_http_client(mcp_asgi_app, test_config["resource_url"]) as http:
        assert (await post_mcp_raw(http, _INIT, headers=headers)).status_code == 403


async def test_handshake_sets_session_id_header(mcp_client) -> None:
    await mcp_client.initialize()
    assert mcp_client.session_id, "initialize response must carry mcp-session-id"


async def test_unknown_session_id_rejected(mcp_client) -> None:
    """A request bearing an unknown ``mcp-session-id`` MUST be refused.

    Different MCP SDK versions disagree on the *exact* status:
    * ``mcp >= ~1.27`` returns ``404 Not Found`` (session doesn't exist).
    * ``mcp ~1.19`` (currently deployed on portal/qa hosts) returns
      ``400 Bad Request`` (treats the unknown id as a malformed handshake).

    Both are spec-compliant -- the contract this test pins is just
    "the server REFUSES the request with a 4xx", NEVER silently treats
    it as the prior session or as a fresh anonymous request.
    """
    await handshake(mcp_client)
    saved = mcp_client._session_id
    mcp_client._session_id = "00000000000000000000000000000000"
    try:
        response = await mcp_client.request("ping", request_id=1)
    finally:
        mcp_client._session_id = saved
    assert response.status_code in {400, 404}, (
        f"unknown session id was not rejected (got {response.status_code}); "
        f"the server is either reusing the prior session or accepting an "
        f"unauthenticated request. Body: {response.text[:200]!r}"
    )


async def test_get_listen_channel_response(mcp_client) -> None:
    """GET on the MCP endpoint either opens SSE or returns 405 — both spec-compliant."""
    import asyncio

    await handshake(mcp_client)
    try:
        response = await asyncio.wait_for(
            mcp_client.get(accept="text/event-stream"), timeout=2.0
        )
    except asyncio.TimeoutError:
        return  # long-lived SSE: by spec, simply staying open is also valid
    assert response.status_code in {200, 405}
    if response.status_code == 200:
        assert "text/event-stream" in response.headers.get("content-type", "")
