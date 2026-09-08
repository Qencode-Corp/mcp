"""L1: Glama inspect process speaks MCP over stdio (no OAuth, no tool execution)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, get_default_environment, stdio_client

from tests._support.snapshots import load_tools_snapshot, normalize_tools_for_snapshot

pytestmark = pytest.mark.protocol

SNAPSHOT = Path(__file__).resolve().parent / "tools_list.snapshot.json"
PROMPTS_SNAPSHOT = Path(__file__).resolve().parent / "prompts_list.snapshot.json"


def _inspect_params() -> StdioServerParameters:
    env = get_default_environment()
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONUTF8"] = "1"
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "qencode_mcp.inspect"],
        env=env,
        cwd=str(Path(__file__).resolve().parents[2]),
    )


def _tool_to_dict(tool: Any) -> dict[str, Any]:
    dumped = tool.model_dump(by_alias=True, exclude_none=False)
    return {
        "name": dumped["name"],
        "description": dumped.get("description"),
        "inputSchema": dumped.get("inputSchema"),
        "outputSchema": dumped.get("outputSchema"),
        "annotations": dumped.get("annotations"),
    }


def _is_tool_error(result: Any) -> bool:
    return bool(getattr(result, "is_error", None) or getattr(result, "isError", None))


def _result_text(result: Any) -> str:
    chunks: list[str] = []
    for block in result.content:
        text = getattr(block, "text", None)
        if text:
            chunks.append(text)
    return " ".join(chunks)


@pytest.mark.asyncio
async def test_inspect_stdio_initialize_lists_same_tools_and_refuses_calls() -> None:
    async with (
        stdio_client(_inspect_params()) as streams,
        ClientSession(*streams) as session,
    ):
        init = await session.initialize()
        info = getattr(init, "server_info", None) or init.serverInfo
        assert info.name == "qencode"

        listed = await session.list_tools()
        actual = normalize_tools_for_snapshot([_tool_to_dict(t) for t in listed.tools])
        expected = load_tools_snapshot(SNAPSHOT)
        assert actual == expected

        prompts = await session.list_prompts()
        names = sorted(p.name for p in prompts.prompts)
        expected_prompts = load_tools_snapshot(PROMPTS_SNAPSHOT)
        assert names == sorted(p["name"] for p in expected_prompts)

        result = await session.call_tool("get_job_status", {"task_token": "x"})
        assert _is_tool_error(result) is True
        text = _result_text(result)
        assert "https://mcp.qencode.com/mcp" in text
        assert "introspection" in text.lower() or "inspect" in text.lower()
