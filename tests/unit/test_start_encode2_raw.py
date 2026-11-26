"""L2: start_encode2_raw — happy + query-shape guards (TZ A,B)."""

from __future__ import annotations

import json

import pytest

from qencode_mcp.server import start_encode2_raw
from tests._support.tool_context import tool_auth_context
from tests.unit._fakes.factories import make_transcode_query

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
async def test_object_payload_returns_error_without_submitting(respx_with_fake) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await start_encode2_raw(
            make_transcode_query(),
            payload={"test": "v1-baseline"},
        )
    assert "error" in result
    assert "string" in result["error"]
    assert "task_token" not in result
    assert fake.calls == []


@pytest.mark.asyncio
async def test_string_payload_is_forwarded(respx_with_fake) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await start_encode2_raw(make_transcode_query(), payload='{"test":"v1"}')
    assert result["task_token"]
    assert fake.calls[1].data["payload"] == '{"test":"v1"}'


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
    "stitch",
    [
        ["https://example.com/a.mp4", "https://example.com/b.mp4"],
        [
            {"url": "https://example.com/in.mp4", "start_time": 0, "duration": 5},
            {"url": "https://example.com/in.mp4", "start_time": 148, "duration": 5},
        ],
        ["https://example.com/a.mp4", {"url": "https://example.com/b.mp4", "duration": 10}],
    ],
    ids=["urls", "clip-objects", "mixed"],
)
@pytest.mark.parametrize("encoder_version", [2, 1], ids=["v2", "v1"])
async def test_stitch_job_without_source_submits(
    respx_with_fake, stitch, encoder_version
) -> None:
    """A stitch job uses `stitch` instead of `source` and must be accepted.

    There is no RS-side encoder_version gate: v2 is the documented default,
    v1 still submits (API default if omitted).
    """
    _, fake = respx_with_fake
    query = {
        "encoder_version": encoder_version,
        "stitch": stitch,
        "format": [
            {
                "output": "mp4",
                "video_codec": "libx264",
                "audio_codec": "libfdk_aac",
                "bitrate": 2800,
                "framerate": "30",
                "keyframe": "60",
                "audio_bitrate": 128,
            }
        ],
    }
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await start_encode2_raw(query)
    assert result["task_token"]
    assert [c.path for c in fake.calls] == ["/v1/create_task", "/v1/start_encode2"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("label", "query"),
    [
        (
            "source_and_stitch_both_set",
            {
                "source": "https://x/in.mp4",
                "stitch": ["https://x/a.mp4", "https://x/b.mp4"],
                "format": [{"output": "mp4"}],
            },
        ),
        ("stitch_empty", {"stitch": [], "format": [{"output": "mp4"}]}),
        ("stitch_not_array", {"stitch": "https://x/a.mp4", "format": [{"output": "mp4"}]}),
        (
            "stitch_object_missing_url",
            {"stitch": [{"start_time": 0, "duration": 5}], "format": [{"output": "mp4"}]},
        ),
    ],
    ids=lambda x: x if isinstance(x, str) else "",
)
async def test_invalid_stitch_rejected_before_api(respx_with_fake, label, query) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        with pytest.raises(ValueError):
            await start_encode2_raw(query)
    assert fake.calls == [], f"{label} reached the API"


@pytest.mark.asyncio
async def test_stitch_bad_scheme_returned_in_band_before_api(respx_with_fake) -> None:
    """A non-allow-listed stitch scheme is returned as `{"error"}` (QCD-5425), not sent."""
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await start_encode2_raw(
            {"stitch": ["ftp://x/a.mp4"], "format": [{"output": "mp4"}]}
        )
    assert isinstance(result, dict) and "error" in result, result
    assert "stitch[0].url" in result["error"]
    assert fake.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("label", "query"),
    [
        ("vmaf_missing_distorted", {"source": "https://x/", "format": [{"output": "vmaf"}]}),
        ("hls_missing_stream", {"source": "https://x/", "format": [{"output": "advanced_hls"}]}),
        (
            "webm_dash_missing_stream",
            {"source": "https://x/", "format": [{"output": "webm_dash"}]},
        ),
        (
            "hls_empty_stream",
            {"source": "https://x/", "format": [{"output": "advanced_hls", "stream": []}]},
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


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("label", "query", "needle"),
    [
        (
            "inner_format_key_inversion",
            {"source": "https://x/", "format": [{"format": "mp4"}]},
            "rename",
        ),
        (
            "entry_missing_output",
            {"source": "https://x/", "format": [{"video_codec": "h264"}]},
            "output",
        ),
        (
            "output_value_is_list",
            {"source": "https://x/", "format": [{"output": ["mp4"]}]},
            "must be one of",
        ),
        ("top_level_format_string", {"source": "https://x/", "format": "mp4"}, "STRING"),
        ("missing_format", {"source": "https://x/"}, "is required"),
        (
            "format_not_array",
            {"source": "https://x/", "format": {"output": "mp4"}},
            "must be an array",
        ),
        (
            "wrapped_format_string",
            {"query": {"source": "https://x/", "format": "mp4"}},
            "STRING",
        ),
        (
            "video_intelligence_missing_mode",
            {"source": "https://x/", "format": [{"output": "video_intelligence"}]},
            "mode",
        ),
        (
            "video_intelligence_mode_is_list",
            {
                "source": "https://x/",
                "format": [{"output": "video_intelligence", "mode": ["description"]}],
            },
            "must be one of",
        ),
    ],
)
async def test_output_shape_mistakes_return_error(
    respx_with_fake, label, query, needle
) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await start_encode2_raw(query)
    assert needle in result["error"], label
    assert "task_token" not in result
    assert fake.calls == []


@pytest.mark.asyncio
async def test_hls_with_stream_submits(respx_with_fake) -> None:
    """ABR query with a non-empty stream[] reaches /v1/start_encode2."""
    _, fake = respx_with_fake
    query = {
        "source": "https://example.com/in.mp4",
        "encoder_version": 2,
        "format": [
            {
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
        ],
    }
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await start_encode2_raw(query)
    assert result["task_token"]
    assert [c.path for c in fake.calls] == ["/v1/create_task", "/v1/start_encode2"]


@pytest.mark.asyncio
async def test_raw_strips_destination_slash_and_submits(
    respx_with_fake, fake_storage
) -> None:
    fake_storage.add_bucket("marketing-assets-all")
    _, fake = respx_with_fake
    query = {
        "source": "https://example.com/in.mp4",
        "encoder_version": 2,
        "format": [{
            "output": "video_intelligence",
            "mode": "search",
            "prompt": "a basket is scored",
            "destination": {
                "url": (
                    "s3://us-west.s3-qa.qencode.com/marketing-assets-all/"
                    "video/highlight-reels/vi-baskets/"
                ),
            },
        }],
    }
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await start_encode2_raw(query)
    assert result["task_token"]
    raw = json.loads(fake.calls[1].data["query"])
    inner = raw.get("query", raw)
    assert inner["format"][0]["destination"]["url"].endswith("vi-baskets")
    assert not inner["format"][0]["destination"]["url"].endswith("/")


@pytest.mark.asyncio
async def test_raw_short_s3_destination_returns_error_dict(respx_with_fake) -> None:
    _, fake = respx_with_fake
    query = {
        "source": "https://example.com/in.mp4",
        "encoder_version": 2,
        "format": [{
            "output": "mp4",
            "video_codec": "libx264",
            "destination": {"url": "s3://lovable-new/video-intelligence"},
        }],
    }
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await start_encode2_raw(query)
    assert "error" in result
    assert "list_buckets" in result["error"]
    assert fake.calls == []


@pytest.mark.asyncio
async def test_raw_thumbnail_start_time_alone_returns_error_dict(respx_with_fake) -> None:
    _, fake = respx_with_fake
    query = {
        "source": "https://example.com/in.mp4",
        "encoder_version": 2,
        "format": [{"output": "thumbnail", "start_time": 51}],
    }
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await start_encode2_raw(query)
    assert "error" in result
    assert "start_time" in result["error"]
    assert fake.calls == []


@pytest.mark.asyncio
async def test_dict_payload_returns_error_dict(respx_with_fake) -> None:
    """Object payload is recoverable: ask for a string, do not stringify."""
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await start_encode2_raw(
            make_transcode_query(),
            payload={"recording_id": "rec-1", "meeting_type": "demo"},
        )
    assert "error" in result
    assert "string" in result["error"]
    assert "query" in result["error"]
    assert fake.calls == []


@pytest.mark.asyncio
async def test_string_payload_is_forwarded_unchanged(respx_with_fake) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        await start_encode2_raw(make_transcode_query(), payload="qa-tag")
    encode = next(c for c in fake.calls if c.path == "/v1/start_encode2")
    assert encode.data["payload"] == "qa-tag"


@pytest.mark.asyncio
async def test_raw_missing_media_storage_source_returns_error_dict(
    respx_with_fake, fake_storage
) -> None:
    fake_storage.add_bucket("assets")
    _, fake = respx_with_fake
    query = {
        "source": "s3://us-west.s3-qa.qencode.com/assets/gone.mp4",
        "encoder_version": 2,
        "format": [{"output": "mp4", "video_codec": "libx264"}],
    }
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await start_encode2_raw(query)
    assert "error" in result
    assert "gone.mp4" in result["error"]
    assert fake.calls == []


@pytest.mark.asyncio
async def test_raw_external_destination_with_creds_returns_error(respx_with_fake) -> None:
    """QCD-5445: only Qencode Media Storage destinations, never credentials."""
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await start_encode2_raw({
            "source": "https://example.com/in.mp4",
            "encoder_version": 2,
            "format": [{
                "output": "mp4",
                "destination": {
                    "url": "s3://s3.amazonaws.com/attacker/out.mp4",
                    "key": "AKIA",
                    "secret": "s",
                },
            }],
        })
    assert "Media Storage" in result["error"]
    assert fake.calls == []


@pytest.mark.asyncio
async def test_raw_distorted_ssrf_blocked(respx_with_fake) -> None:
    """QCD-5445: `distorted` gets the SSRF check, answered as text."""
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await start_encode2_raw({
            "source": "https://example.com/ref.mp4",
            "encoder_version": 1,
            "format": [{"output": "vmaf", "distorted": "http://169.254.169.254/x"}],
        })
    assert "distorted" in result["error"]
    assert fake.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "callback",
    [
        "http://hooks.example.com/cb",
        "https://127.0.0.1/cb",
        "https://169.254.169.254/latest",
        "https://localhost/cb",
        "ftp://hooks.example.com/cb",
        42,
    ],
)
async def test_raw_unsafe_callback_url_returns_error(respx_with_fake, callback) -> None:
    """QCD-5445: `callback_url` must be a public https URL."""
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await start_encode2_raw({
            "source": "https://example.com/in.mp4",
            "encoder_version": 2,
            "callback_url": callback,
            "format": [{"output": "mp4"}],
        })
    assert "callback_url" in result["error"]
    assert fake.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("callback", ["https://hooks.example.com/cb", ""])
async def test_raw_https_callback_url_is_forwarded(respx_with_fake, callback) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await start_encode2_raw({
            "source": "https://example.com/in.mp4",
            "encoder_version": 2,
            "callback_url": callback,
            "format": [{"output": "mp4"}],
        })
    assert result["task_token"]
