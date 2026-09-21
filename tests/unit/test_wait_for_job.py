"""L2: wait_for_job is a tombstone — no poll, immediate redirect to list_jobs.

Kept in ``tools/list`` so old chats do not get "tool not found". The
handler must not hit ``/v1/status`` even when the caller passes a huge
``timeout_seconds``.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from qencode_mcp.server import wait_for_job
from tests._support.tool_context import tool_auth_context

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
async def test_returns_tombstone_without_status_call(respx_with_fake) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context():
        result = await wait_for_job("tok-abc", timeout_seconds=120, poll_interval=1)
    assert result["deprecated"] is True
    assert result["task_token"] == "tok-abc"
    assert result["use"] == "list_jobs"
    assert "list_jobs" in result["instructions"]
    assert "get_job_status" in result["instructions"]
    assert not [c for c in fake.calls if c.path == "/v1/status"]


@pytest.mark.asyncio
async def test_does_not_derive_session_token(respx_with_fake) -> None:
    async with tool_auth_context():
        with patch(
            "qencode_mcp.server.tools.derive_session_token", new_callable=AsyncMock
        ) as derive:
            await wait_for_job("tok-abc", timeout_seconds=10**9, poll_interval=1)
    derive.assert_not_called()


@pytest.mark.asyncio
async def test_ignored_timeout_args_still_accepted(respx_with_fake) -> None:
    """Old clients still send timeout_seconds / poll_interval; schema stays."""
    async with tool_auth_context():
        result = await wait_for_job(
            "tok-abc", timeout_seconds=-5, poll_interval=0
        )
    assert result["deprecated"] is True
    assert result["task_token"] == "tok-abc"


@pytest.mark.asyncio
async def test_strips_task_token(respx_with_fake) -> None:
    async with tool_auth_context():
        result = await wait_for_job("  tok-abc  \n")
    assert result["task_token"] == "tok-abc"
