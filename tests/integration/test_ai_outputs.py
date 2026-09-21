"""L3 — AI / analysis outputs new in the ``add_ai_outputs`` branch.

These job-creating tests exercise the outputs that ``test_per_tool_happy`` /
``test_e2e`` never touch (they only cover mp4 + thumbnails): Video
Intelligence (``categorization``), ``ai_detection``,
``smart_thumbnail``, and ``get_job_status_detailed`` against a *multi-rendition*
job (so the per-rendition enrichment actually has more than one output to
carry).

All are ``l3_nightly`` + ``l3_creates_jobs``: each submits a real job to
api-qa, so they run only in the full nightly profile, never on the cheap
per-PR pass. Sources come from the seed manifest; Video Intelligence uses the
``vi_source`` entry because VI enforces duration >=10s AND resolution
360x360-5184x2160 AND aspect 1:1-2.4:1 — the 5s ``tiny_mp4`` (too short) and
the vertical clip (aspect < 1:1) don't qualify — and because VI is pickier
than ai_detection about decoding the source (the tiny samplelib clips fail VI
frame-sampling with "Unable to process video file").

Outputs are submitted WITHOUT a ``destination`` so results land in Qencode's
24-hour temp bucket and the result files are fetchable with no credentials
(same pattern as ``test_e2e``).

The VI and ai_detection tests also read their result file through
``fetch_job_result`` (QCD-4560) and cross-check it against a plain
unauthenticated GET. That is the only automated proof that the server-side
read works against the real temp bucket — the barrier it exists to bypass
(robots.txt 403 + Cloudflare bot management) cannot be reproduced offline.
"""

from __future__ import annotations

import httpx
import pytest

from tests.integration._support.call_context import DirectCallContext
from tests.integration._support.job_budget import JobBudget
from tests.integration._support.naming import payload_tag
from tests.integration._support.poll import poll_until_terminal
from tests.integration._support.seed import SeedVideo
from tests.integration._support.tool_schemas import validate_tool_output

pytestmark = pytest.mark.l3


def _text_result_url(final_status: dict) -> str | None:
    """Build the downloadable result-file URL from a terminal ``texts[]`` entry.

    Video Intelligence / ai_detection write their structured verdict to a JSON
    file, not into the status payload. The status exposes the folder base
    (``texts[].url``) and the filename (``texts[].storage.names.json``); the
    concrete file lives at ``base + '/' + json_name``.
    """
    for entry in final_status.get("texts") or []:
        if not isinstance(entry, dict):
            continue
        base = entry.get("url") or entry.get("download_url")
        if not base:
            continue
        names = (entry.get("storage") or {}).get("names") or {}
        json_name = names.get("json")
        return f"{base.rstrip('/')}/{json_name}" if json_name else base
    return None


def _output_url(final_status: dict) -> str | None:
    for key in ("images", "videos"):
        for entry in final_status.get(key) or []:
            if isinstance(entry, dict) and entry.get("url"):
                return entry["url"]
    return None


async def _get_json(url: str) -> dict:
    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as http:
        resp = await http.get(url)
        resp.raise_for_status()
        return resp.json()


async def _tool_result_json(mcp_ctx: DirectCallContext, url: str) -> dict:
    """Read the same result file through ``fetch_job_result`` (QCD-4560).

    This is the only layer that can prove the tool's reason for existing: the
    temp bucket answers ``robots.txt`` with 403 and sits behind Cloudflare bot
    management, so a client-side fetcher gets "failed to fetch" where the RS
    succeeds. ``_get_json`` above is the unauthenticated control — asserting
    both agree also rules out the tool mangling the body (sanitisation strips
    characters from ``result_content``, so ``result_json`` is what a caller
    should trust for structure).
    """
    out = await mcp_ctx.call_tool("fetch_job_result", {"url": url})
    validate_tool_output("fetch_job_result", out)
    assert out["truncated"] is False, f"result file unexpectedly truncated: {out['size_bytes']}"
    assert out["size_bytes"] > 0, f"result file is empty: {out}"
    parsed = out.get("result_json")
    assert isinstance(parsed, dict), f"result file did not parse as a JSON object: {out}"
    return parsed


async def _head(url: str) -> httpx.Response:
    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as http:
        return await http.head(url)


# ---------------------------------------------------------------------------
# Video Intelligence — categorization e2e (result file is the deliverable)
# ---------------------------------------------------------------------------


@pytest.mark.l3_creates_jobs
@pytest.mark.l3_nightly
async def test_video_intelligence_categorization_e2e(
    mcp_ctx: DirectCallContext,
    seed_videos: dict[str, SeedVideo],
    l3_budget: JobBudget,
) -> None:
    """Submit VI ``categorization`` (temp storage), wait, parse ``categorization.json``.

    Asserts the whole VI pipeline: terminal ``completed`` + the result file
    lands in ``texts[]`` + it parses to the documented
    ``{"categories": [{"name", "rating"}, ...]}`` shape.
    """
    l3_budget.charge()
    source = seed_videos["vi_source"].url
    submitted = await mcp_ctx.call_tool(
        "transcode_video",
        {
            "source": source,
            "outputs": [{"output": "video_intelligence", "mode": "categorization"}],
            "payload": payload_tag("vi_categorization_e2e"),
        },
    )
    final = await poll_until_terminal(
        mcp_ctx, submitted["task_token"], timeout_seconds=480, poll_interval=10
    )
    assert final.get("status") == "completed", f"unexpected terminal state: {final}"

    file_url = _text_result_url(final)
    assert file_url, f"no VI result file in terminal status: {final}"
    assert file_url.startswith("https://"), file_url

    result = await _get_json(file_url)
    categories = result.get("categories")
    assert isinstance(categories, list) and categories, f"bad categorization payload: {result}"
    first = categories[0]
    assert "name" in first and "rating" in first, f"bad category entry: {first}"

    # Same file through the tool an agent actually uses.
    via_tool = await _tool_result_json(mcp_ctx, file_url)
    assert via_tool.get("categories") == categories, (
        f"fetch_job_result disagrees with a direct read: {via_tool}"
    )


# ---------------------------------------------------------------------------
# AI detection e2e (verdict file is the deliverable)
# ---------------------------------------------------------------------------


@pytest.mark.l3_creates_jobs
@pytest.mark.l3_nightly
async def test_ai_detection_e2e(
    mcp_ctx: DirectCallContext,
    seed_videos: dict[str, SeedVideo],
    l3_budget: JobBudget,
) -> None:
    """Submit ``ai_detection`` (temp storage), wait, parse the verdict JSON.

    ``ai_detection`` has no duration floor like VI, so the 5s ``tiny_mp4`` is
    fine. Asserts terminal ``completed`` + the result file parses and carries
    a ``verdict`` field.
    """
    l3_budget.charge()
    source = seed_videos["tiny_mp4"].url
    submitted = await mcp_ctx.call_tool(
        "transcode_video",
        {
            "source": source,
            "outputs": [{"output": "ai_detection"}],
            "payload": payload_tag("ai_detection_e2e"),
        },
    )
    final = await poll_until_terminal(
        mcp_ctx, submitted["task_token"], timeout_seconds=480, poll_interval=10
    )
    assert final.get("status") == "completed", f"unexpected terminal state: {final}"

    file_url = _text_result_url(final)
    assert file_url, f"no ai_detection result file in terminal status: {final}"
    result = await _get_json(file_url)
    assert "verdict" in result, f"ai_detection payload missing verdict: {result}"

    via_tool = await _tool_result_json(mcp_ctx, file_url)
    assert via_tool.get("verdict") == result["verdict"], (
        f"fetch_job_result disagrees with a direct read: {via_tool}"
    )


# ---------------------------------------------------------------------------
# smart_thumbnail e2e (image output)
# ---------------------------------------------------------------------------


@pytest.mark.l3_creates_jobs
@pytest.mark.l3_nightly
async def test_smart_thumbnail_e2e(
    mcp_ctx: DirectCallContext,
    seed_videos: dict[str, SeedVideo],
    l3_budget: JobBudget,
) -> None:
    """AI-picked poster frame comes back HEAD-able as an image."""
    l3_budget.charge()
    source = seed_videos["tiny_mp4"].url
    submitted = await mcp_ctx.call_tool(
        "transcode_video",
        {
            "source": source,
            "outputs": [{"output": "smart_thumbnail", "total": 1, "width": 640, "height": 360}],
            "payload": payload_tag("smart_thumbnail_e2e"),
        },
    )
    final = await poll_until_terminal(
        mcp_ctx, submitted["task_token"], timeout_seconds=480, poll_interval=10
    )
    assert final.get("status") == "completed", f"unexpected terminal state: {final}"

    output_url = _output_url(final)
    assert output_url, f"no smart_thumbnail output URL: {final}"
    head = await _head(output_url)
    assert head.status_code == 200, head.text
    content_type = (head.headers.get("content-type") or "").lower()
    assert "image/" in content_type or "octet-stream" in content_type, content_type


# ---------------------------------------------------------------------------
# get_job_status_detailed against a MULTI-rendition job (enrichment coverage)
# ---------------------------------------------------------------------------


@pytest.mark.l3_creates_jobs
@pytest.mark.l3_nightly
async def test_get_job_status_detailed_multi_rendition(
    mcp_ctx: DirectCallContext,
    seed_videos: dict[str, SeedVideo],
    l3_budget: JobBudget,
) -> None:
    """Detailed status on a 2-rendition mp4 ladder returns both enriched outputs.

    The existing L3 detailed test reuses a single-mp4 baseline, so it can't
    prove the master hop returns *per-rendition* detail for more than one
    output. This submits two mp4 renditions and asserts the detailed view
    validates against the schema and carries both outputs.
    """
    l3_budget.charge()
    source = seed_videos["tiny_mp4"].url
    submitted = await mcp_ctx.call_tool(
        "transcode_video",
        {
            "source": source,
            "outputs": [
                {
                    "output": "mp4",
                    "video_codec": "libx264",
                    "audio_codec": "libfdk_aac",
                    "resolution": 240,
                    "optimize_bitrate": 1,
                    "audio_bitrate": 64,
                },
                {
                    "output": "mp4",
                    "video_codec": "libx264",
                    "audio_codec": "libfdk_aac",
                    "resolution": 360,
                    "optimize_bitrate": 1,
                    "audio_bitrate": 64,
                },
            ],
            "payload": payload_tag("detailed_multi_rendition"),
        },
    )
    final = await poll_until_terminal(
        mcp_ctx, submitted["task_token"], timeout_seconds=480, poll_interval=10
    )
    assert final.get("status") == "completed", f"unexpected terminal state: {final}"

    detailed = await mcp_ctx.call_tool(
        "get_job_status_detailed", {"task_token": submitted["task_token"]}
    )
    validate_tool_output("get_job_status_detailed", detailed)
    assert len(detailed.get("videos") or []) >= 2, (
        f"expected 2 renditions in detailed status, got: {detailed.get('videos')}"
    )
