"""Poll get_job_status in the L3 harness (not via wait_for_job).

wait_for_job is a tombstone and no longer waits. Tests that need a
terminal job must poll here.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from tests.integration._support.call_context import MCPCallContext

_TERMINAL = {"completed", "error", "failed"}


async def poll_until_terminal(
    mcp_ctx: MCPCallContext,
    task_token: str,
    *,
    timeout_seconds: float = 420,
    poll_interval: float = 5,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_seconds
    last: dict[str, Any] = {}
    while True:
        last = await mcp_ctx.call_tool("get_job_status", {"task_token": task_token})
        status = last.get("status") if isinstance(last, dict) else None
        if status in _TERMINAL or (isinstance(last, dict) and last.get("error")):
            return last
        if time.monotonic() >= deadline:
            raise AssertionError(
                f"job {task_token!r} not terminal within {timeout_seconds}s — "
                f"last status: {last!r}"
            )
        await asyncio.sleep(poll_interval)
