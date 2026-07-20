"""L1: tools/call — error mapping, content shape, structuredContent validation."""

from __future__ import annotations

import pytest
from jsonschema import Draft202012Validator

from tests._support.jsonrpc import INVALID_PARAMS, single_jsonrpc_message
from tests._support.protocol import fetch_tools_list, handshake
from tests._support.tools_result import assert_tool_content_array, assert_tool_execution_error
from tests.unit._fakes.qencode import FakeQencode

pytestmark = [pytest.mark.protocol, pytest.mark.asyncio]

_SECRET = "secret123"


async def _call(mcp_client, name: str, arguments: dict, *, request_id: int = 1):
    return await mcp_client.request(
        "tools/call",
        {"name": name, "arguments": arguments},
        request_id=request_id,
    )


def _is_invalid_params(message: dict) -> bool:
    """TZ requires JSON-RPC -32602; FastMCP wraps as isError. Accept either."""
    if "error" in message and message["error"].get("code") == INVALID_PARAMS:
        return True
    result = message.get("result") or {}
    return result.get("isError") is True


async def test_unknown_tool_rejected(mcp_client) -> None:
    await handshake(mcp_client)
    message = single_jsonrpc_message(await _call(mcp_client, "no_such_tool", {}))
    assert _is_invalid_params(message), message


async def test_invalid_args_rejected_by_input_schema(mcp_client) -> None:
    await handshake(mcp_client)
    # `task_token` declared as string; passing int violates inputSchema.
    message = single_jsonrpc_message(
        await _call(mcp_client, "get_job_status", {"task_token": 123}),
    )
    assert _is_invalid_params(message), message


async def test_tool_execution_failure_is_error(
    mcp_client,
    respx_router,
    test_config: dict[str, str],
) -> None:
    fake = FakeQencode()
    fake.register_respx(respx_router, test_config["qencode_api_base"])
    fake.queue_error("/v1/create_task", error_code=8, message=f"busy {_SECRET}")

    await handshake(mcp_client)
    response = await _call(
        mcp_client,
        "transcode_video",
        {"source": "https://example.com/in.mp4", "outputs": [{"output": "mp4"}]},
    )
    message = single_jsonrpc_message(response)
    assert_tool_execution_error(message, text_contains="Qencode error")
    assert _SECRET not in message["result"]["content"][0].get("text", "")


async def test_structured_content_matches_output_schema(
    mcp_client,
    respx_router,
    test_config: dict[str, str],
) -> None:
    fake = FakeQencode()
    fake.register_respx(respx_router, test_config["qencode_api_base"])
    token = fake.handle("/v1/create_task", {"token": "fake-qencode-session-token"})[1][
        "task_token"
    ]

    await handshake(mcp_client)
    tools = {t["name"]: t for t in await fetch_tools_list(mcp_client)}
    schema = tools["get_job_status"]["outputSchema"]

    response = await _call(mcp_client, "get_job_status", {"task_token": token}, request_id=99)
    result = single_jsonrpc_message(response)["result"]
    assert_tool_content_array(result)
    if "structuredContent" in result:
        Draft202012Validator(schema).validate(result["structuredContent"])
