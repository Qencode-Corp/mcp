"""L2: transcode_video — happy + input validation table (TZ A,B) + secret-leak guard."""

from __future__ import annotations

import json

import pytest

from qencode_mcp.errors import QencodeAPIError
from qencode_mcp.server import transcode_video
from tests._support.tool_context import tool_auth_context

pytestmark = pytest.mark.unit


def _start_encode2_query(fake) -> dict:
    assert len(fake.calls) >= 2
    raw = fake.calls[1].data["query"]
    parsed = json.loads(raw)
    return parsed.get("query", parsed)


@pytest.mark.asyncio
async def test_happy_path_calls_create_and_start(respx_with_fake) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await transcode_video(
            "https://example.com/in.mp4",
            [{"output": "mp4", "video_codec": "libx264"}],
        )
    assert result["task_token"]
    assert [c.path for c in fake.calls] == ["/v1/create_task", "/v1/start_encode2"]
    assert _start_encode2_query(fake)["encoder_version"] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("outputs", "expected_version"),
    [
        ([{"output": "smart_thumbnail", "total": 1}], 2),
        ([{"output": "m4a", "audio_codec": "libfdk_aac"}], 2),
        ([{"output": "vmaf", "distorted": "https://example.com/ref.mp4"}], 1),
        ([{"output": "ai_detection"}], 2),
        ([{"output": "video_intelligence", "mode": "description"}], 2),
    ],
)
async def test_injects_encoder_version_when_omitted(
    respx_with_fake, outputs, expected_version
) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        await transcode_video("https://example.com/in.mp4", outputs)
    assert _start_encode2_query(fake)["encoder_version"] == expected_version


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "entry",
    [
        {"output": "video_intelligence", "mode": "description"},
        {"output": "video_intelligence", "mode": "categorization"},
        {"output": "video_intelligence", "mode": "moderation"},
        {"output": "video_intelligence", "mode": "custom", "prompt": "How many cars?"},
        {"output": "video_intelligence", "mode": "search", "prompt": "man talking"},
        {
            "output": "video_intelligence",
            "mode": "search",
            "media_prompt": "https://example.com/frame.jpg",
        },
    ],
    ids=lambda e: e.get("mode", "?")
    + ("-media" if "media_prompt" in e else ("-prompt" if "prompt" in e else "")),
)
async def test_video_intelligence_valid_modes_reach_api(respx_with_fake, entry) -> None:
    """Every documented VI mode (with its required fields) is forwarded verbatim.

    Guards against a validation regression that would over-reject a legitimate
    mode. Asserts the ``mode`` survives into the submitted ``format`` entry.
    """
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        await transcode_video("https://example.com/in.mp4", [entry])
    submitted = _start_encode2_query(fake)["format"][0]
    assert submitted["mode"] == entry["mode"]
    assert submitted["output"] == "video_intelligence"


@pytest.mark.asyncio
async def test_ai_detection_minimal_reaches_api(respx_with_fake) -> None:
    """A bare ``ai_detection`` entry needs no extra fields and defaults to v2."""
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        await transcode_video("https://example.com/in.mp4", [{"output": "ai_detection"}])
    query = _start_encode2_query(fake)
    assert query["format"][0]["output"] == "ai_detection"
    assert query["encoder_version"] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("label", "kwargs"),
    [
        ("empty_outputs", {"source": "https://x/", "outputs": []}),
        ("format_output_inversion", {"source": "https://x/", "outputs": [{"format": "mp4"}]}),
        ("missing_output_key", {"source": "https://x/", "outputs": [{"video_codec": "h264"}]}),
        ("unknown_output_value", {"source": "https://x/", "outputs": [{"output": "wmv"}]}),
        ("output_not_a_dict", {"source": "https://x/", "outputs": ["mp4"]}),
        ("vmaf_missing_distorted", {"source": "https://x/", "outputs": [{"output": "vmaf"}]}),
        (
            "video_intelligence_missing_mode",
            {"source": "https://x/", "outputs": [{"output": "video_intelligence"}]},
        ),
        (
            "video_intelligence_features_not_mode",
            {
                "source": "https://x/",
                "outputs": [{"output": "video_intelligence", "features": ["description"]}],
            },
        ),
        (
            "video_intelligence_invalid_mode",
            {
                "source": "https://x/",
                "outputs": [{"output": "video_intelligence", "mode": "summarize"}],
            },
        ),
        (
            "video_intelligence_custom_missing_prompt",
            {
                "source": "https://x/",
                "outputs": [{"output": "video_intelligence", "mode": "custom"}],
            },
        ),
        (
            "video_intelligence_search_missing_prompt_and_media",
            {
                "source": "https://x/",
                "outputs": [{"output": "video_intelligence", "mode": "search"}],
            },
        ),
    ],
    ids=lambda x: x if isinstance(x, str) else "",
)
async def test_invalid_inputs_rejected_before_api(respx_with_fake, label, kwargs) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        with pytest.raises(ValueError):
            await transcode_video(**kwargs)
    assert fake.calls == [], f"{label} reached the API"


@pytest.mark.asyncio
async def test_qencode_api_error_message_redacts_secret(respx_with_fake) -> None:
    _, fake = respx_with_fake
    fake.queue_error("/v1/create_task", error_code=8, message="busy secret123")
    async with tool_auth_context(scopes=["transcoding:write"]):
        with pytest.raises(QencodeAPIError) as exc:
            await transcode_video("https://example.com/in.mp4", [{"output": "mp4"}])
    assert exc.value.code == 8
    assert "secret123" not in str(exc.value)
