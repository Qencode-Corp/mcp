"""L3 E2E — full create → wait → HEAD on the actual output URL.

Phase 2 §"End-to-end flows" requires at least one test that follows the
whole pipeline through to a real, fetchable output URL (terminal state +
output URL presence + HEAD returns 200 with a reasonable content-type).

We satisfy this with **default-storage tests** that submit jobs *without*
a ``destination`` field. Qencode then parks the output in its own
24-hour temporary bucket and hands us a public download URL in
``videos[].url`` / ``images[].url``. That URL is HEAD-able without any
S3 credentials, the file vanishes by itself after ~24 h, and no
external infrastructure (S3 bucket, IAM creds, janitor cron) is needed
for the suite to be "done" against Phase 2's checklist.
"""

from __future__ import annotations

import httpx
import pytest

from tests.integration._support.call_context import DirectCallContext
from tests.integration._support.job_budget import JobBudget
from tests.integration._support.naming import payload_tag
from tests.integration._support.presets import qa_mp4_240p_baseline, qa_thumbnails_default
from tests.integration._support.seed import SeedVideo

pytestmark = pytest.mark.l3


def _extract_output_url(final_status: dict) -> str | None:
    """Pull the first ``videos[].url`` / ``images[].url`` out of a terminal status.

    Both arrays may be present depending on what the job produced
    (mp4 lands in ``videos``, thumbnails land in ``images``). We accept
    either so this helper is shared by the video and thumbnail tests.
    """
    for key in ("videos", "images"):
        for entry in final_status.get(key) or []:
            if isinstance(entry, dict) and entry.get("url"):
                return entry["url"]
    return None


async def _head(url: str) -> httpx.Response:
    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as http:
        return await http.head(url)


# ---------------------------------------------------------------------------
# Mandatory L3 e2e — Qencode 24h default storage (no destination at all)
# ---------------------------------------------------------------------------


@pytest.mark.l3_creates_jobs
@pytest.mark.l3_nightly
async def test_e2e_transcode_default_storage_then_head_check(
    mcp_ctx: DirectCallContext,
    seed_videos: dict[str, SeedVideo],
    l3_budget: JobBudget,
) -> None:
    """#13 — submit (no destination), wait to terminal, HEAD the 24h-storage URL.

    Phase 2 mandates one e2e flow with a real HEAD-check on the output;
    this is that test. We deliberately omit ``destination`` so Qencode
    uses its built-in 24h public bucket — output URL is HEAD-able with
    no credentials, and the file auto-expires.
    """
    l3_budget.charge()
    source = seed_videos["tiny_mp4"].url
    tag = payload_tag("e2e_mp4_default")

    submitted = await mcp_ctx.call_tool(
        "transcode_video",
        {
            "source": source,
            "outputs": [qa_mp4_240p_baseline()],
            "payload": tag,
        },
    )

    final = await mcp_ctx.call_tool(
        "wait_for_job",
        # 420s instead of 300s: observed peaks of ~292s on api-qa during
        # mid-day load, leaving zero slack. Bumping gives ~30 % headroom
        # without doubling the test duration in the common case.
        {"task_token": submitted["task_token"], "timeout_seconds": 420, "poll_interval": 5},
    )
    assert final.get("status") == "completed", f"unexpected terminal state: {final}"

    output_url = _extract_output_url(final)
    assert output_url, f"no output URL in terminal status: {final}"
    assert output_url.startswith("https://"), f"expected https output URL, got {output_url!r}"

    head = await _head(output_url)
    assert head.status_code == 200, head.text
    content_type = (head.headers.get("content-type") or "").lower()
    assert "video/mp4" in content_type or "octet-stream" in content_type, (
        f"unexpected content-type {content_type!r} for {output_url}"
    )


@pytest.mark.l3_creates_jobs
@pytest.mark.l3_nightly
async def test_e2e_thumbnails_default_storage_then_head_check(
    mcp_ctx: DirectCallContext,
    seed_videos: dict[str, SeedVideo],
    l3_budget: JobBudget,
) -> None:
    """#14 — thumbnails output via default storage; at least one jpg comes back HEAD-able."""
    l3_budget.charge()
    source = seed_videos["tiny_mp4"].url
    tag = payload_tag("e2e_thumbnails_default")

    submitted = await mcp_ctx.call_tool(
        "transcode_video",
        {
            "source": source,
            "outputs": [qa_thumbnails_default()],
            "payload": tag,
        },
    )

    final = await mcp_ctx.call_tool(
        "wait_for_job",
        # Same headroom rationale as the mp4 e2e above. Single-thumbnail
        # is usually <30 s but QA queues can stall.
        {"task_token": submitted["task_token"], "timeout_seconds": 420, "poll_interval": 5},
    )
    assert final.get("status") == "completed", f"unexpected terminal state: {final}"

    output_url = _extract_output_url(final)
    assert output_url, f"no thumbnail URL in terminal status: {final}"
    assert output_url.startswith("https://"), f"expected https output URL, got {output_url!r}"

    head = await _head(output_url)
    assert head.status_code == 200, head.text
    content_type = (head.headers.get("content-type") or "").lower()
    assert "image/" in content_type or "octet-stream" in content_type, (
        f"unexpected content-type {content_type!r} for {output_url}"
    )
