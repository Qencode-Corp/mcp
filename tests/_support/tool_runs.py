"""Minimal happy-path invocations for parametrized tool contract tests."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from qencode_mcp.server import (
    fetch_qencode_doc,
    get_job_status,
    search_qencode_docs,
    start_encode2_raw,
    transcode_video,
    wait_for_job,
)
from tests._support.tool_context import tool_auth_context
from tests.unit._fakes.factories import make_transcode_query
from tests.unit._fakes.qencode import FakeQencode, JobStatus

ToolRunner = Callable[[FakeQencode], Awaitable[dict[str, Any]]]


async def _transcode(fake: FakeQencode) -> dict[str, Any]:
    async with tool_auth_context(scopes=["transcoding:write"]):
        return await transcode_video(
            "https://example.com/in.mp4",
            [{"output": "mp4", "video_codec": "libx264"}],
        )


async def _start_raw(fake: FakeQencode) -> dict[str, Any]:
    async with tool_auth_context(scopes=["transcoding:write"]):
        return await start_encode2_raw(make_transcode_query())


async def _job_status(fake: FakeQencode) -> dict[str, Any]:
    body = fake.handle("/v1/create_task", {"token": "fake-qencode-session-token"})[1]
    token = body["task_token"]
    fake.set_job_status(token, JobStatus.COMPLETED, percent=100)
    async with tool_auth_context():
        return await get_job_status(token)


async def _wait(fake: FakeQencode) -> dict[str, Any]:
    from unittest.mock import AsyncMock, patch

    body = fake.handle("/v1/create_task", {"token": "fake-qencode-session-token"})[1]
    token = body["task_token"]
    fake.handle(
        "/v1/start_encode2",
        {
            "task_token": token,
            "query": '{"query": {"source": "https://example.com/v.mp4", "format": []}}',
        },
    )
    async with tool_auth_context():
        with patch("qencode_mcp.server.tools.asyncio.sleep", new_callable=AsyncMock):
            return await wait_for_job(token, timeout_seconds=60, poll_interval=1)


async def _search(fake: FakeQencode) -> dict[str, Any]:
    async with tool_auth_context(scopes=["transcoding:read"]):
        return await search_qencode_docs("hls", limit=3)


async def _fetch(fake: FakeQencode) -> dict[str, Any]:
    async with tool_auth_context(scopes=["transcoding:read"]):
        return await fetch_qencode_doc("qencode://docs/best-practices")


TOOL_RUNNERS: dict[str, ToolRunner] = {
    "transcode_video": _transcode,
    "start_encode2_raw": _start_raw,
    "get_job_status": _job_status,
    "wait_for_job": _wait,
    "search_qencode_docs": _search,
    "fetch_qencode_doc": _fetch,
}
