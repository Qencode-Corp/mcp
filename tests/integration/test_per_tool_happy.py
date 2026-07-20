"""L3 per-tool happy paths — every tool returns sane data against live QA.

Phase 2 §"Cost containment" calls for "Cancel jobs after assertion".
The Qencode v1 API has no cancel/delete endpoint (see
``ASSUMPTIONS.md`` → "No cancel API"), so we cannot literally cancel
a submitted job. The achievable budget win is **consolidation**: the
status/wait tests reuse a single shared baseline job via the
module-scoped ``shared_baseline_job`` fixture instead of submitting a
new one. Tests that need to prove a specific source-shape is accepted
by api-qa (no-audio, vertical) still submit their own jobs — that's
the entire point of those tests, so they pay one job each.
"""

from __future__ import annotations

import pytest

from tests.integration._support.call_context import DirectCallContext
from tests.integration._support.job_budget import JobBudget
from tests.integration._support.naming import payload_tag
from tests.integration._support.presets import qa_mp4_240p_baseline, qa_mp4_240p_no_audio
from tests.integration._support.seed import SeedVideo
from tests.integration._support.tool_schemas import validate_tool_output

pytestmark = pytest.mark.l3


def _basic_mp4_outputs() -> list[dict]:
    return [qa_mp4_240p_baseline()]


@pytest.fixture(scope="module")
def _mcp_ctx_module(l3_config) -> DirectCallContext:
    """Module-scoped twin of ``mcp_ctx``.

    ``conftest.py::mcp_ctx`` is function-scoped, which is correct for
    per-test isolation but blocks any module-scoped fixture from
    consuming it (pytest raises ``ScopeMismatch``). The DirectCallContext
    itself holds nothing mutable beyond an ``AccessTokenWithClaims``, so
    sharing one across the tests in this module is safe and lets
    ``shared_baseline_job`` exist at module scope.
    """
    return DirectCallContext(
        user_sub=l3_config.user_sub,
        project_id=l3_config.project_id,
        account_id=l3_config.account_id,
    )


@pytest.fixture(scope="module")
async def shared_baseline_job(
    _mcp_ctx_module: DirectCallContext,
    seed_videos: dict[str, SeedVideo],
    l3_budget: JobBudget,
) -> dict:
    """One submit, many readers.

    Returns the raw ``transcode_video`` result (carrying ``task_token``)
    so downstream tests can call ``get_job_status`` / ``wait_for_job``
    against it without spending a separate budget slot. Module-scoped
    on purpose: function scope would defeat the point, session scope
    would let a flake in module A poison module B.

    Phase 2 §"Cost containment" — "Cancel jobs after assertion" — is
    impossible against Qencode v1 (no cancel endpoint). This fixture
    is the realised version of that intent: fewer jobs created, same
    assertions executed.
    """
    l3_budget.charge()
    source = seed_videos["tiny_mp4"].url
    result = await _mcp_ctx_module.call_tool(
        "transcode_video",
        {
            "source": source,
            "outputs": _basic_mp4_outputs(),
            "payload": payload_tag("shared_baseline"),
        },
    )
    validate_tool_output("transcode_video", result)
    return result


# ---------------------------------------------------------------------------
# Tools that submit jobs
# ---------------------------------------------------------------------------


@pytest.mark.l3_creates_jobs
@pytest.mark.l3_full_only
async def test_transcode_video_happy_returns_task_token(
    mcp_ctx: DirectCallContext,
    seed_videos: dict[str, SeedVideo],
    l3_budget: JobBudget,
) -> None:
    """#7 — minimal transcode succeeds; result matches declared tool schema."""
    l3_budget.charge()
    source = seed_videos["tiny_mp4"].url
    result = await mcp_ctx.call_tool(
        "transcode_video",
        {
            "source": source,
            "outputs": _basic_mp4_outputs(),
            "payload": payload_tag("transcode_video_happy"),
        },
    )
    validate_tool_output("transcode_video", result)


@pytest.mark.l3_creates_jobs
@pytest.mark.l3_full_only
async def test_start_encode2_raw_happy_returns_task_token(
    mcp_ctx: DirectCallContext,
    seed_videos: dict[str, SeedVideo],
    l3_budget: JobBudget,
) -> None:
    """#8 — raw passthrough tool result matches declared tool schema."""
    l3_budget.charge()
    source = seed_videos["tiny_mp4"].url
    result = await mcp_ctx.call_tool(
        "start_encode2_raw",
        {
            "query": {
                "source": source,
                "encoder_version": 2,
                "format": _basic_mp4_outputs(),
            },
            "payload": payload_tag("start_encode2_raw_happy"),
        },
    )
    validate_tool_output("start_encode2_raw", result)


@pytest.mark.l3_creates_jobs
@pytest.mark.l3_full_only
async def test_get_job_status_returns_valid_shape(
    mcp_ctx: DirectCallContext,
    shared_baseline_job: dict,
) -> None:
    """#9 — status response for a baseline job matches the schema.

    Reuses ``shared_baseline_job`` instead of submitting its own job:
    ``get_job_status`` is a pure read and asserts only on response
    shape, so creating a second job for it would burn a budget slot
    for no incremental signal (Phase 2 §"Cost containment" — "Cancel
    jobs after assertion", honoured by simply not creating the job).
    """
    status = await mcp_ctx.call_tool(
        "get_job_status", {"task_token": shared_baseline_job["task_token"]}
    )
    validate_tool_output("get_job_status", status)


@pytest.mark.l3_creates_jobs
@pytest.mark.l3_full_only
async def test_get_job_status_detailed_returns_valid_shape(
    mcp_ctx: DirectCallContext,
    shared_baseline_job: dict,
) -> None:
    """#9b — detailed status for the baseline job matches the schema.

    Reuses ``shared_baseline_job`` with no extra submit — same cost model as
    ``test_get_job_status_returns_valid_shape``. Exercises the live
    compact-status → master ``status_url`` hop (when the job exposes one)
    against real QA infrastructure.
    """
    detailed = await mcp_ctx.call_tool(
        "get_job_status_detailed",
        {"task_token": shared_baseline_job["task_token"]},
    )
    validate_tool_output("get_job_status_detailed", detailed)


@pytest.mark.l3_creates_jobs
@pytest.mark.l3_full_only
async def test_wait_for_job_reaches_terminal_state(
    mcp_ctx: DirectCallContext,
    shared_baseline_job: dict,
) -> None:
    """#10 — polling drives the baseline job to a terminal state; final body matches schema.

    Shares ``shared_baseline_job`` with ``test_get_job_status_*``;
    ``wait_for_job`` is a long-poll over the same task_token and the
    extra latency on top of the status read is what we actually want
    to exercise here (per-poll re-derivation, terminal-state mapping).
    """
    final = await mcp_ctx.call_tool(
        "wait_for_job",
        {
            # QA queue depth is unpredictable; 300s buys headroom for the
            # tiny 5-second sample even when the queue is busy. Don't
            # crank this further without a real reason — long waits eat
            # into the runner timeout.
            "task_token": shared_baseline_job["task_token"],
            "timeout_seconds": 300,
            "poll_interval": 5,
        },
    )
    validate_tool_output("wait_for_job", final)
    assert final.get("status") in {"completed", "error", "failed"} or final.get("error"), (
        f"job did not reach terminal state within timeout — last status: "
        f"{final.get('status')!r}, error: {final.get('error')!r}"
    )


# ---------------------------------------------------------------------------
# Seed-coverage happy paths — exercise the other shape-classes pinned in
# tests/integration/_seed/resources.json (Phase 2 §"Seed data: 3-5 short
# test videos"). Submit-only, no wait_for_job: a clean task_token from
# api-qa means the upstream parser accepted the source shape, which is
# the only thing these tests are here to prove. Burning ~5 min on a
# wait_for_job for each of these would add no signal — failures land
# at submit time, not at terminal.
# ---------------------------------------------------------------------------


@pytest.mark.l3_creates_jobs
@pytest.mark.l3_full_only
async def test_transcode_no_audio_source_happy_returns_task_token(
    mcp_ctx: DirectCallContext,
    seed_videos: dict[str, SeedVideo],
    l3_budget: JobBudget,
) -> None:
    """Source without an audio track is accepted by Qencode with the no-audio preset.

    Demanding ``audio_bitrate`` on a stream with no source audio is a
    documented Qencode pitfall (job fails outright or produces a silent
    track depending on encoder version). The ``qa_mp4_240p_no_audio``
    preset deliberately omits audio parameters, and pairing it with the
    ``tiny_mp4_no_audio`` seed exercises the no-audio-source code path
    end to end at submit time.
    """
    l3_budget.charge()
    video = seed_videos["tiny_mp4_no_audio"]
    assert video.audio_codec is None, (
        "seed manifest drift: tiny_mp4_no_audio gained an audio track — "
        "either pick a different seed or update this test's preset"
    )
    result = await mcp_ctx.call_tool(
        "transcode_video",
        {
            "source": video.url,
            "outputs": [qa_mp4_240p_no_audio()],
            "payload": payload_tag("transcode_no_audio_happy"),
        },
    )
    validate_tool_output("transcode_video", result)


@pytest.mark.l3_creates_jobs
@pytest.mark.l3_full_only
async def test_transcode_vertical_source_happy_returns_task_token(
    mcp_ctx: DirectCallContext,
    seed_videos: dict[str, SeedVideo],
    l3_budget: JobBudget,
) -> None:
    """Portrait (9:16) source is accepted; the baseline preset doesn't trip on orientation.

    Catches the regression where a height/resolution-based ladder would
    silently up-scale a 1080-wide portrait source to landscape, or where
    a future Qencode preset would reject portrait dimensions outright.
    Submit-only is enough — a parser-side rejection (the realistic
    failure mode) surfaces here without paying for a 5-minute encode.
    """
    l3_budget.charge()
    video = seed_videos["tiny_vertical_mp4"]
    result = await mcp_ctx.call_tool(
        "transcode_video",
        {
            "source": video.url,
            "outputs": [qa_mp4_240p_baseline()],
            "payload": payload_tag("transcode_vertical_happy"),
        },
    )
    validate_tool_output("transcode_video", result)


# ---------------------------------------------------------------------------
# Local-only tools (no upstream calls; still validates wiring with real auth)
# ---------------------------------------------------------------------------


async def test_search_qencode_docs_returns_hits(mcp_ctx: DirectCallContext) -> None:
    """#11 — local docs search result matches the declared tool schema."""
    result = await mcp_ctx.call_tool(
        "search_qencode_docs", {"query": "hls abr", "limit": 3}
    )
    validate_tool_output("search_qencode_docs", result)
    # Schema permits empty hits (the query may legitimately match nothing);
    # for "hls abr" we expect at least one hit, so assert that separately.
    assert result["hits"], "expected at least one hit for query 'hls abr'"


async def test_fetch_qencode_doc_returns_known_uri(mcp_ctx: DirectCallContext) -> None:
    """#12 — fetching a known canonical recipe URI returns markdown content."""
    result = await mcp_ctx.call_tool(
        "fetch_qencode_doc", {"uri": "qencode://recipe/hls_abr"}
    )
    validate_tool_output("fetch_qencode_doc", result)
    assert result.get("uri") == "qencode://recipe/hls_abr"
