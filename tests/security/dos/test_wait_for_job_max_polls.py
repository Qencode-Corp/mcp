"""L5 / MCP10: ``wait_for_job`` no longer polls, so a huge timeout cannot pin a worker.

``wait_for_job`` used to honour ``MAX_POLLS`` as a loop ceiling. It is now
a tombstone: even ``timeout_seconds=1e9`` must return immediately with
zero ``/v1/status`` calls. ``MAX_POLLS`` itself stays pinned at 720 so a
future poller cannot silently drop to a tiny cap.

Anchored at OWASP MCP10 and THREAT_MODEL.md §2 (T6).
"""

from __future__ import annotations

import pytest

from qencode_mcp.dos import MAX_POLLS
from qencode_mcp.server import wait_for_job
from tests._support.tool_context import tool_auth_context

pytestmark = pytest.mark.security


async def test_huge_timeout_does_not_poll(respx_with_fake) -> None:
    """``timeout_seconds=1e9`` must not hit ``/v1/status`` even once."""
    _, fake = respx_with_fake
    async with tool_auth_context():
        result = await wait_for_job(
            "tok-dos",
            timeout_seconds=10**9,
            poll_interval=1,
        )

    assert result.get("deprecated") is True, result
    assert result.get("use") == "list_jobs"
    assert not [c for c in fake.calls if c.path == "/v1/status"]


def test_max_polls_is_at_least_one_hour_at_default_interval() -> None:
    """Pin the historical cap so an accidental drop to ``MAX_POLLS = 10`` fails CI.

    720 × 5 s = 1 hour. The constant is no longer enforced by ``wait_for_job``
    but stays as the documented ceiling if polling is reintroduced.
    """
    assert MAX_POLLS == 720, (
        f"MAX_POLLS drifted to {MAX_POLLS}. Update this assertion AND the "
        f"docstring of MAX_POLLS in src/qencode_mcp/dos.py to match the new "
        f"value before merging."
    )
