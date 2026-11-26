"""Unit tests for ``list_jobs`` argument guards and mapping through the tool."""

from __future__ import annotations

import pytest

from qencode_mcp.server import list_jobs, refresh_jobs
from qencode_mcp.server.tools import _LIST_JOBS_MAX, _normalize_task_tokens
from tests._support.tool_context import tool_auth_context
from tests.unit._fakes.qencode import FakeQencode, JobStatus

pytestmark = pytest.mark.unit


def test_normalize_task_tokens_dedupes_and_strips() -> None:
    assert _normalize_task_tokens([" a ", "a", "b"]) == ["a", "b"]


@pytest.mark.asyncio
async def test_list_jobs_empty_tokens_returns_card() -> None:
    """An empty batch is a card with a note, not a failed tool call."""
    async with tool_auth_context():
        result = await list_jobs([])
    assert result["jobs"] == []
    assert result["job_count"] == 0
    assert result["error_count"] == 0
    assert "task_tokens" in result["client_note"]


def test_normalize_task_tokens_rejects_empty_and_oversize() -> None:
    with pytest.raises(ValueError, match="required"):
        _normalize_task_tokens([])
    with pytest.raises(ValueError, match="non-empty"):
        _normalize_task_tokens(["", "x"])
    too_many = [f"tok-{i}" for i in range(_LIST_JOBS_MAX + 1)]
    with pytest.raises(ValueError, match="capped"):
        _normalize_task_tokens(too_many)


@pytest.mark.asyncio
async def test_list_jobs_maps_mixed_statuses(respx_with_fake) -> None:
    _, fake = respx_with_fake
    assert isinstance(fake, FakeQencode)
    token = fake.handle("/v1/create_task", {"token": "fake-qencode-session-token"})[1][
        "task_token"
    ]
    fake.set_job_status(token, JobStatus.COMPLETED, percent=100)
    fake.jobs[token].videos = [{"url": "https://cdn.qencode.com/out.mp4", "size": "12.5"}]
    async with tool_auth_context():
        result = await list_jobs([token, token])
    assert result["job_count"] == 1
    assert result["jobs"][0]["status"] == "completed"
    assert result["jobs"][0]["outputs"][0]["url"].endswith("out.mp4")
    assert result["client_note"] is None
    assert result["next"] is not None
    assert "open_player" in result["next"]
    assert "out.mp4" in result["next"]
    # Compact already has an output URL — do not hit the master status_url.
    assert not any(c.path.startswith("/status/") for c in fake.calls)


@pytest.mark.asyncio
async def test_list_jobs_maps_completed_plus_error_flag_to_error(respx_with_fake) -> None:
    _, fake = respx_with_fake
    token = fake.handle("/v1/create_task", {"token": "fake-qencode-session-token"})[1][
        "task_token"
    ]
    fake.set_job_status(
        token,
        JobStatus.COMPLETED,
        percent=0,
        error=1,
        error_description="Download error: maximum number of attempts reached 3",
    )
    async with tool_auth_context():
        result = await list_jobs([token])
    assert result["jobs"][0]["status"] == "error"
    assert result["error_count"] == 1
    assert "maximum number of attempts" in result["jobs"][0]["error"]
    assert result["jobs"][0]["outputs"] == []
    assert result["jobs"][0]["size"] == ""
    assert result["next"] is None
    assert not any(c.path.startswith("/status/") for c in fake.calls)


@pytest.mark.asyncio
async def test_list_jobs_follows_master_for_completed_stub_and_inflight(
    respx_with_fake,
) -> None:
    _, fake = respx_with_fake
    stub = fake.handle("/v1/create_task", {"token": "fake-qencode-session-token"})[1][
        "task_token"
    ]
    inflight = fake.handle("/v1/create_task", {"token": "fake-qencode-session-token"})[1][
        "task_token"
    ]
    fake.set_job_status(stub, JobStatus.COMPLETED, percent=100)
    fake.jobs[stub].videos = []
    fake.auto_complete_after_polls = 99
    fake.set_job_status(inflight, JobStatus.PROCESSING, percent=40)
    fake.jobs[inflight].videos = []
    fake.calls.clear()
    async with tool_auth_context():
        result = await list_jobs([stub, inflight])
    paths = [c.path for c in fake.calls]
    assert paths.count("/v1/status") >= 1
    assert any(p == f"/status/{stub}" for p in paths), paths
    assert any(p == f"/status/{inflight}" for p in paths), paths
    assert result["jobs"][0]["status"] == "completed"
    assert result["jobs"][1]["status"] in {"encoding", "queued"}


@pytest.mark.asyncio
async def test_refresh_jobs_returns_same_card_rows(respx_with_fake) -> None:
    _, fake = respx_with_fake
    token = fake.handle("/v1/create_task", {"token": "fake-qencode-session-token"})[1][
        "task_token"
    ]
    fake.set_job_status(token, JobStatus.COMPLETED, percent=100)
    fake.jobs[token].videos = [{"url": "https://cdn.qencode.com/out.mp4", "size": "12.5"}]
    async with tool_auth_context():
        listed = await list_jobs([token])
        refreshed = await refresh_jobs([token])
    assert refreshed["jobs"] == listed["jobs"]
    assert refreshed["job_count"] == listed["job_count"]
    assert refreshed["error_count"] == listed["error_count"]
