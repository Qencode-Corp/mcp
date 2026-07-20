"""L1: JSON-RPC framing on the wire."""

from __future__ import annotations

import json

import pytest

from tests._support.jsonrpc import (
    INVALID_PARAMS,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    assert_jsonrpc_error,
    jsonrpc_messages,
    single_jsonrpc_message,
)
from tests._support.protocol import handshake

pytestmark = pytest.mark.protocol

_UNKNOWN_METHOD_CODES = {METHOD_NOT_FOUND, INVALID_PARAMS}


@pytest.mark.asyncio
async def test_non_json_body_returns_parse_error(mcp_client) -> None:
    await handshake(mcp_client)
    response = await mcp_client.post_raw(b"{not json}")
    assert response.status_code == 400
    assert_jsonrpc_error(single_jsonrpc_message(response), code=PARSE_ERROR)


@pytest.mark.asyncio
async def test_unknown_method_returns_jsonrpc_error(mcp_client) -> None:
    await handshake(mcp_client)
    message = single_jsonrpc_message(
        await mcp_client.post_json(
            {"jsonrpc": "2.0", "id": 1, "method": "foo/bar", "params": {}},
        ),
    )
    assert message["error"]["code"] in _UNKNOWN_METHOD_CODES


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "params",
    [
        {},
        {"name": "get_job_status", "arguments": "not-an-object"},
    ],
)
async def test_tools_call_invalid_params(mcp_client, params: dict) -> None:
    await handshake(mcp_client)
    message = single_jsonrpc_message(
        await mcp_client.post_json(
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": params},
        ),
    )
    assert_jsonrpc_error(message, code=INVALID_PARAMS, request_id=2)


@pytest.mark.asyncio
@pytest.mark.parametrize("request_id", [42, "42"])
async def test_response_id_matches_request_id(mcp_client, request_id: int | str) -> None:
    await handshake(mcp_client)
    message = single_jsonrpc_message(
        await mcp_client.post_json(
            {"jsonrpc": "2.0", "id": request_id, "method": "ping"},
        ),
    )
    assert message.get("id") == request_id


@pytest.mark.asyncio
async def test_notification_has_no_response_body(mcp_client) -> None:
    await handshake(mcp_client)
    response = await mcp_client.post_json(
        {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {}},
    )
    assert response.status_code == 202
    assert response.text.strip() == ""
    assert jsonrpc_messages(response) == []


@pytest.mark.asyncio
async def test_jsonrpc_batch_array_is_rejected(mcp_client) -> None:
    await handshake(mcp_client)
    batch = [
        {"jsonrpc": "2.0", "id": 1, "method": "ping"},
        {"jsonrpc": "2.0", "id": 2, "method": "ping"},
    ]
    response = await mcp_client.post_raw(json.dumps(batch).encode("utf-8"))
    assert response.status_code == 400
    assert single_jsonrpc_message(response)["error"]["code"] == INVALID_PARAMS
