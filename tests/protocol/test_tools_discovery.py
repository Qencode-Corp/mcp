"""L1: tools/list discovery + annotations.expected.json."""

from __future__ import annotations

import pytest

from tests._support.annotations import assert_tools_match_expected
from tests._support.protocol import fetch_tools_list
from tests._support.schemas import (
    MIN_TOOL_DESCRIPTION_LEN,
    TOOL_NAME_PATTERN,
    assert_strict_object_schema,
    assert_valid_json_schema,
)

pytestmark = pytest.mark.protocol


@pytest.mark.asyncio
async def test_tools_list_discovery_and_annotations(mcp_client) -> None:
    tools = await fetch_tools_list(mcp_client)
    assert len(tools) >= 1
    assert_tools_match_expected(tools)

    for tool in tools:
        name = tool["name"]
        assert TOOL_NAME_PATTERN.match(name)
        assert len(tool.get("description") or "") > MIN_TOOL_DESCRIPTION_LEN
        assert_strict_object_schema(tool["inputSchema"], label=f"{name}.inputSchema")
        out = tool.get("outputSchema")
        if out is not None:
            assert_valid_json_schema(out, label=f"{name}.outputSchema")
