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
        ([{"output": "waveform"}], 2),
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
            "hls_missing_stream",
            {"source": "https://x/", "outputs": [{"output": "advanced_hls"}]},
        ),
        (
            "dash_missing_stream",
            {"source": "https://x/", "outputs": [{"output": "advanced_dash"}]},
        ),
        (
            "hls_audio_missing_stream",
            {"source": "https://x/", "outputs": [{"output": "hls_audio"}]},
        ),
        (
            "hls_empty_stream",
            {"source": "https://x/", "outputs": [{"output": "advanced_hls", "stream": []}]},
        ),
        (
            "hls_stream_not_list",
            {
                "source": "https://x/",
                "outputs": [{"output": "advanced_hls", "stream": {"resolution": 720}}],
            },
        ),
        (
            "hls_stream_entry_not_object",
            {"source": "https://x/", "outputs": [{"output": "advanced_hls", "stream": [720]}]},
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
async def test_hls_without_stream_names_recipe(respx_with_fake) -> None:
    """Bare advanced_hls must fail before the API and point at the HLS recipe."""
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        with pytest.raises(ValueError, match="stream") as exc:
            await transcode_video(
                "https://example.com/in.mp4",
                [{"output": "advanced_hls"}],
            )
    assert "qencode://recipe/hls_abr" in str(exc.value)
    assert getattr(exc.value, "detail", "") == "abr_missing_stream"
    assert fake.calls == []


@pytest.mark.asyncio
async def test_hls_with_stream_reaches_api(respx_with_fake) -> None:
    """A valid single-rung HLS entry is forwarded, not over-rejected."""
    _, fake = respx_with_fake
    entry = {
        "output": "advanced_hls",
        "segment_duration": 6,
        "stream": [
            {
                "video_codec": "libx264",
                "audio_codec": "libfdk_aac",
                "resolution": 720,
                "framerate": "30",
                "keyframe": "60",
                "optimize_bitrate": 1,
                "audio_bitrate": 128,
            }
        ],
    }
    async with tool_auth_context(scopes=["transcoding:write"]):
        await transcode_video("https://example.com/in.mp4", [entry])
    submitted = _start_encode2_query(fake)["format"][0]
    assert submitted["output"] == "advanced_hls"
    assert len(submitted["stream"]) == 1


@pytest.mark.asyncio
async def test_qencode_api_error_message_redacts_secret(respx_with_fake) -> None:
    _, fake = respx_with_fake
    fake.queue_error("/v1/create_task", error_code=8, message="busy secret123")
    async with tool_auth_context(scopes=["transcoding:write"]):
        with pytest.raises(QencodeAPIError) as exc:
            await transcode_video("https://example.com/in.mp4", [{"output": "mp4"}])
    assert exc.value.code == 8
    assert "secret123" not in str(exc.value)


@pytest.mark.asyncio
async def test_vi_search_missing_prompt_returns_error_dict(respx_with_fake) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await transcode_video(
            "https://example.com/in.mp4",
            [{"output": "video_intelligence", "mode": "search"}],
        )
    assert "error" in result
    assert "prompt" in result["error"]
    assert "task_token" not in result
    assert fake.calls == []


@pytest.mark.asyncio
async def test_vi_search_prompt_alias_reaches_api(respx_with_fake) -> None:
    """Agents invent `search_prompt`; rewrite it to `prompt` and submit."""
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await transcode_video(
            "https://example.com/in.mp4",
            [{
                "output": "video_intelligence",
                "mode": "search",
                "search_prompt": "a goal is scored",
            }],
        )
    assert result["task_token"]
    submitted = _start_encode2_query(fake)["format"][0]
    assert submitted["prompt"] == "a goal is scored"
    assert "search_prompt" not in submitted


@pytest.mark.asyncio
async def test_thumbnail_time_in_seconds_returns_error_dict(respx_with_fake) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await transcode_video(
            "https://example.com/in.mp4",
            [{"output": "thumbnail", "time": 4797, "resolution": 720}],
        )
    assert "error" in result
    assert "0.0–1.0" in result["error"] or "0.0-1.0" in result["error"]
    assert "frame_number" in result["error"]
    assert "start_time" in result["error"]
    assert fake.calls == []


@pytest.mark.asyncio
async def test_thumbnail_fraction_time_reaches_api(respx_with_fake) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await transcode_video(
            "https://example.com/in.mp4",
            [{"output": "thumbnail", "time": 0.5, "resolution": 720}],
        )
    assert result["task_token"]
    assert _start_encode2_query(fake)["format"][0]["time"] == 0.5


@pytest.mark.asyncio
async def test_thumbnail_start_time_alone_returns_error_dict(respx_with_fake) -> None:
    """start_time is clip trim — API still requires time or frame_number."""
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await transcode_video(
            "https://example.com/in.mp4",
            [{"output": "thumbnail", "start_time": 51, "resolution": 720}],
        )
    assert "error" in result
    assert "start_time" in result["error"]
    assert "time" in result["error"]
    assert fake.calls == []


@pytest.mark.asyncio
async def test_thumbnail_frame_number_reaches_api(respx_with_fake) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await transcode_video(
            "https://example.com/in.mp4",
            [{"output": "thumbnail", "frame_number": 1000, "resolution": 720}],
        )
    assert result["task_token"]
    assert _start_encode2_query(fake)["format"][0]["frame_number"] == 1000


@pytest.mark.asyncio
async def test_thumbnail_bare_returns_error_dict(respx_with_fake) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await transcode_video(
            "https://example.com/in.mp4",
            [{"output": "thumbnail", "resolution": 720}],
        )
    assert "error" in result
    assert "time" in result["error"]
    assert fake.calls == []


@pytest.mark.asyncio
async def test_destination_trailing_slash_is_stripped(respx_with_fake) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await transcode_video(
            "https://example.com/in.mp4",
            [{
                "output": "video_intelligence",
                "mode": "description",
                "destination": {"url": "s3://us-west.s3.qencode.com/b/vi-baskets/"},
            }],
        )
    assert result["task_token"]
    url = _start_encode2_query(fake)["format"][0]["destination"]["url"]
    assert url == "s3://us-west.s3.qencode.com/b/vi-baskets"


@pytest.mark.asyncio
async def test_short_s3_destination_returns_error_dict(respx_with_fake) -> None:
    """QCD-4790: `s3://<bucket>/key` is generic S3, not Media Storage."""
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await transcode_video(
            "https://example.com/in.mp4",
            [{
                "output": "mp4",
                "video_codec": "libx264",
                "destination": {
                    "url": "s3://august-test1-september/out.mp4",
                },
            }],
        )
    assert "error" in result
    assert "s3://<region>.s3.qencode.com" in result["error"]
    assert "list_buckets" in result["error"]
    assert fake.calls == []


@pytest.mark.asyncio
async def test_short_s3_destination_with_creds_reaches_api(respx_with_fake) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await transcode_video(
            "https://example.com/in.mp4",
            [{
                "output": "mp4",
                "video_codec": "libx264",
                "destination": {
                    "url": "s3://my-aws-bucket/out.mp4",
                    "key": "AKIAEXAMPLE",
                    "secret": "secret",
                },
            }],
        )
    assert result["task_token"]
    dest = _start_encode2_query(fake)["format"][0]["destination"]
    assert dest["url"] == "s3://my-aws-bucket/out.mp4"


@pytest.mark.asyncio
async def test_eu_central_qencode_s3_destination_reaches_api(respx_with_fake) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await transcode_video(
            "https://example.com/in.mp4",
            [{
                "output": "mp4",
                "video_codec": "libx264",
                "destination": {
                    "url": (
                        "s3://eu-central.s3.qencode.com/"
                        "august-test1-september/out.mp4"
                    ),
                },
            }],
        )
    assert result["task_token"]
    url = _start_encode2_query(fake)["format"][0]["destination"]["url"]
    assert url.startswith("s3://eu-central.s3.qencode.com/")
