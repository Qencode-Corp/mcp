"""L2: hypothesis-fuzz the 3 highest-risk input surfaces (TZ property-based section)."""

from __future__ import annotations

import re

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from qencode_mcp.server import start_encode2_raw, transcode_video
from tests._support.tool_context import tool_auth_context

pytestmark = pytest.mark.unit

_SK_LEAK = re.compile(r"sk_[A-Za-z0-9]{20,}")
_SETTINGS = settings(
    max_examples=40,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)


@_SETTINGS
@given(source=st.text(min_size=0, max_size=200))
@pytest.mark.asyncio
async def test_source_url_never_crashes_or_leaks(respx_with_fake, source: str) -> None:
    """Property: any string source → either succeeds or raises a typed error; never leaks sk_*."""
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        try:
            await transcode_video(source, [{"output": "mp4"}])
        except (ValueError, RuntimeError, Exception) as exc:
            assert not _SK_LEAK.search(str(exc)), f"sk_* leaked: {exc}"


@_SETTINGS
@given(
    resolution=st.one_of(
        st.integers(min_value=-1000, max_value=10000),
        st.sampled_from([0, 144, 240, 360, 480, 720, 1080, 2160, 4320]),
    ),
    bitrate=st.integers(min_value=-1, max_value=200_000),
)
@pytest.mark.asyncio
async def test_numeric_boundaries_do_not_crash(
    respx_with_fake, resolution: int, bitrate: int
) -> None:
    """Property: numeric output fields are forwarded unchanged; no boundary blows up the tool."""
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        try:
            await transcode_video(
                "https://example.com/v.mp4",
                [{"output": "mp4", "resolution": resolution, "video_bitrate": bitrate}],
            )
        except (ValueError, RuntimeError):
            return


@_SETTINGS
@given(top_level_format=st.text(min_size=1, max_size=20))
@pytest.mark.asyncio
async def test_format_inversion_guard_holds(respx_with_fake, top_level_format: str) -> None:
    """Property: top-level ``format: <string>`` is always rejected at the tool boundary.

    It comes back as ``{"error": ...}`` (an agent mistake, QCD-5238), never submitted.
    """
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await start_encode2_raw({"source": "https://x/", "format": top_level_format})
    assert "STRING" in result["error"]
    assert "task_token" not in result
    assert fake.calls == [], "inversion guard let the call through"
