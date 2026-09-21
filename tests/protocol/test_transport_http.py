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


async def test_post_accepts_json_only_client(mcp_asgi_app, bearer_token, test_config) -> None:
    """``json_response`` mode answers in plain JSON, so SSE need not be accepted.

    A client offering only ``application/json`` is exactly what the stateless
    setup is for; rejecting it (406, as dual-Accept mode does) would defeat it.
    """
    base = test_config["resource_url"]
    headers = mcp_post_headers(base, bearer_token=bearer_token)
    headers["Accept"] = "application/json"
    async with make_asgi_http_client(mcp_asgi_app, base) as http:
        assert (await post_mcp_raw(http, _INIT, headers=headers)).status_code == 200


async def test_post_requires_json_accept(mcp_asgi_app, bearer_token, test_config) -> None:
    """A client that accepts ONLY SSE cannot read a JSON body — refuse it."""
    base = test_config["resource_url"]
    headers = mcp_post_headers(base, bearer_token=bearer_token)
    headers["Accept"] = "text/event-stream"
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


async def test_handshake_issues_no_session_id(mcp_client) -> None:
    """Stateless HTTP must NOT hand out an ``mcp-session-id``.

    Issuing one is what broke Claude Desktop's Connectors page: the id lives in
    a single process's RAM, so every deploy invalidated it, and the page does
    not echo it back anyway. No id means nothing to expire and nothing to
    mismatch.
    """
    await mcp_client.initialize()
    assert mcp_client.session_id is None, (
        "server issued an mcp-session-id — stateless_http is off, and clients "
        "that cannot carry the id will be refused after the next restart"
    )


async def test_stale_session_id_is_ignored(mcp_client) -> None:
    """A leftover id from a previous process MUST NOT fail the request.

    This is the regression that made "Couldn't reload tools from the server"
    permanent: stateful mode answered a stale id with 400/404, and the client
    kept sending the one it had cached. Stateless mode has no session table to
    miss, so the id is simply irrelevant.
    """
    await handshake(mcp_client)
    mcp_client._session_id = "00000000000000000000000000000000"
    response = await mcp_client.request("ping", request_id=1)
    assert response.status_code == 200, response.text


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


async def test_http_app_keeps_stateless_json_flags(mcp_asgi_app) -> None:  # noqa: ARG001
    """Wrappers around ``streamable_http_app`` must forward transport kwargs.

    mcp 2.x defaults are stateful + SSE. If any of the three monkeypatches
    (OAuth hints, usage lifespan, DoS) call the original factory with no
    kwargs, we silently go back to issuing session ids.
    """
    from qencode_mcp.server.app import mcp

    manager = mcp.session_manager
    assert manager.stateless is True
    assert manager.json_response is True
