"""L2: start_encode2_raw — happy + query-shape guards (TZ A,B)."""

from __future__ import annotations

import pytest

from qencode_mcp.server import start_encode2_raw
from tests._support.tool_context import tool_auth_context
from tests.unit._fakes.factories import make_transcode_query

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
async def test_happy_path_submits_job(respx_with_fake) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await start_encode2_raw(make_transcode_query())
    assert result["task_token"]
    assert [c.path for c in fake.calls] == ["/v1/create_task", "/v1/start_encode2"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "entry",
    [
        {"output": "video_intelligence", "mode": "description"},
        {"output": "video_intelligence", "mode": "categorization"},
        {"output": "video_intelligence", "mode": "moderation"},
        {"output": "video_intelligence", "mode": "custom", "prompt": "How many cars?"},
        {"output": "video_intelligence", "mode": "search", "prompt": "man talking"},
        {"output": "ai_detection"},
    ],
    ids=lambda e: e["output"] + ("-" + e["mode"] if "mode" in e else ""),
)
async def test_ai_outputs_reach_api(respx_with_fake, entry) -> None:
    """Valid VI (each mode) + ai_detection queries pass the raw-shape guards."""
    _, fake = respx_with_fake
    query = {"source": "https://example.com/in.mp4", "encoder_version": 2, "format": [entry]}
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await start_encode2_raw(query)
    assert result["task_token"]
    assert [c.path for c in fake.calls] == ["/v1/create_task", "/v1/start_encode2"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("label", "query"),
    [
        ("top_level_format_string", {"source": "https://x/", "format": "mp4"}),
        ("inner_format_key_inversion", {"source": "https://x/", "format": [{"format": "mp4"}]}),
        ("missing_format", {"source": "https://x/"}),
        ("format_not_array", {"source": "https://x/", "format": {"output": "mp4"}}),
        ("entry_missing_output", {"source": "https://x/", "format": [{"video_codec": "h264"}]}),
        ("vmaf_missing_distorted", {"source": "https://x/", "format": [{"output": "vmaf"}]}),
        (
            "video_intelligence_missing_mode",
            {"source": "https://x/", "format": [{"output": "video_intelligence"}]},
        ),
        (
            "video_intelligence_custom_missing_prompt",
            {
                "source": "https://x/",
                "format": [{"output": "video_intelligence", "mode": "custom"}],
            },
        ),
        (
            "video_intelligence_search_missing_prompt_and_media",
            {
                "source": "https://x/",
                "format": [{"output": "video_intelligence", "mode": "search"}],
            },
        ),
    ],
    ids=lambda x: x if isinstance(x, str) else "",
)
async def test_invalid_query_rejected_before_api(respx_with_fake, label, query) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        with pytest.raises(ValueError):
            await start_encode2_raw(query)
    assert fake.calls == [], f"{label} reached the API"
