"""L2-C: each tool's return value matches its declared outputSchema (one parametrized test)."""

from __future__ import annotations

import pytest

from qencode_mcp.server.tool_output_schemas import TOOL_OUTPUT_SCHEMAS
from tests._support.output_validation import assert_result_matches_output_schema
from tests._support.tool_runs import TOOL_RUNNERS

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
@pytest.mark.parametrize("tool_name", sorted(TOOL_RUNNERS))
async def test_tool_result_matches_output_schema(
    respx_with_fake,
    tool_name: str,
) -> None:
    _, fake = respx_with_fake
    result = await TOOL_RUNNERS[tool_name](fake)
    assert_result_matches_output_schema(
        result,
        TOOL_OUTPUT_SCHEMAS[tool_name],
        label=tool_name,
    )
