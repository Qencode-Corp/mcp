"""L5 / MCP10: ``wait_for_job`` honours the ``MAX_POLLS`` ceiling.

``wait_for_job`` exposes ``timeout_seconds`` to the caller. A malicious
or buggy client that passes ``timeout_seconds=1e9`` must not be able
to pin an event-loop slot indefinitely; the ``MAX_POLLS`` cap in
``src/qencode_mcp/dos.py`` converts the runaway timeout into a graceful
early return with the last observed status.

This file pins three invariants:

1. The cap fires *before* the deadline when the upstream never reaches
   a terminal state.
2. The returned status is the last non-terminal one we observed, not
   an empty dict or an exception.
3. We do not loop one extra time after the cap is hit (i.e. the
   number of upstream ``/v1/status`` calls equals ``MAX_POLLS``,
   never ``MAX_POLLS + 1``).

Anchored at OWASP MCP10 and THREAT_MODEL.md §2 (T6).
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from qencode_mcp.dos import MAX_POLLS
from qencode_mcp.server import wait_for_job
from tests._support.tool_context import tool_auth_context
from tests.unit._fakes.qencode import FakeQencode

# asyncio_mode = "auto" handles ``async def`` tests; the explicit
# ``pytest.mark.asyncio`` is dropped from ``pytestmark`` so the one
# synchronous test below ("MAX_POLLS sanity") does not raise a
# ``PytestWarning`` for being marked async.
pytestmark = pytest.mark.security


async def _provisioned_token(fake: FakeQencode) -> str:
    """Run the create_task + start_encode2 dance against the in-process fake."""
    body = fake.handle("/v1/create_task", {"token": "fake-qencode-session-token"})[1]
    token = body["task_token"]
    fake.handle(
        "/v1/start_encode2",
        {
            "task_token": token,
            "query": '{"query": {"source": "https://example.com/v.mp4", "format": []}}',
        },
    )
    return token


async def test_max_polls_caps_runaway_timeout(respx_with_fake) -> None:
    """``timeout_seconds`` set absurdly high but the job never completes →
    the cap kicks in and ``wait_for_job`` returns after exactly
    ``MAX_POLLS`` upstream status calls.
    """
    _, fake = respx_with_fake
    # Auto-complete threshold above the cap → the fake never marks the
    # job terminal, so only the MAX_POLLS guard can stop us.
    fake.auto_complete_after_polls = MAX_POLLS * 10

    async with tool_auth_context():
        with patch("qencode_mcp.server.tools.asyncio.sleep", new_callable=AsyncMock):
            result = await wait_for_job(
                await _provisioned_token(fake),
                timeout_seconds=10**9,
                poll_interval=1,
            )

    assert result.get("status") in {"processing", "queued"}, (
        f"Expected the last observed non-terminal status, got {result!r}. "
        f"If status is None / empty the cap exited the loop before "
        f"recording any state."
    )

    status_calls = [c for c in fake.calls if c.path == "/v1/status"]
    assert len(status_calls) == MAX_POLLS, (
        f"wait_for_job made {len(status_calls)} status calls; expected exactly "
        f"MAX_POLLS={MAX_POLLS}. Off by one means we're either looping one "
        f"extra time after the cap or exiting one early."
    )


async def test_max_polls_does_not_fire_when_job_completes_early(respx_with_fake) -> None:
    """Defensive: the cap must not poison happy-path runs.

    With ``auto_complete_after_polls=3`` the job goes terminal long
    before ``MAX_POLLS``, and ``wait_for_job`` should return with
    ``status=completed`` after 3 polls — exactly the same behaviour as
    before the cap existed.
    """
    _, fake = respx_with_fake
    fake.auto_complete_after_polls = 3

    async with tool_auth_context():
        with patch("qencode_mcp.server.tools.asyncio.sleep", new_callable=AsyncMock):
            result = await wait_for_job(
                await _provisioned_token(fake),
                timeout_seconds=120,
                poll_interval=1,
            )

    assert result["status"] == "completed"

    status_calls = [c for c in fake.calls if c.path == "/v1/status"]
    assert len(status_calls) == 3, (
        f"Happy path made {len(status_calls)} status calls; expected 3 "
        f"(the configured auto_complete_after_polls). The MAX_POLLS cap "
        f"is interfering with normal termination."
    )


async def test_sleep_is_not_called_after_cap(respx_with_fake) -> None:
    """The cap exits *before* the final sleep, so ``asyncio.sleep`` is
    awaited exactly ``MAX_POLLS - 1`` times — never ``MAX_POLLS``.

    This pins the loop structure: the sleep must remain at the *end*
    of the iteration, so the cap check short-circuits the last sleep
    and we don't waste a poll_interval after deciding to return.
    """
    _, fake = respx_with_fake
    fake.auto_complete_after_polls = MAX_POLLS * 10

    sleep_mock = AsyncMock()
    async with tool_auth_context():
        with patch("qencode_mcp.server.tools.asyncio.sleep", sleep_mock):
            await wait_for_job(
                await _provisioned_token(fake),
                timeout_seconds=10**9,
                poll_interval=1,
            )

    assert sleep_mock.await_count == MAX_POLLS - 1, (
        f"asyncio.sleep was awaited {sleep_mock.await_count} times; expected "
        f"MAX_POLLS - 1 = {MAX_POLLS - 1}. If it's MAX_POLLS the cap is "
        f"awaiting one extra sleep after deciding to return; if it's "
        f"MAX_POLLS - 2 we're exiting one iteration too early."
    )


def test_max_polls_is_at_least_one_hour_at_default_interval() -> None:
    """Pin the cap so an accidental drop to ``MAX_POLLS = 10`` fails CI.

    The default ``poll_interval`` in ``wait_for_job`` is 5.0 s; at
    ``MAX_POLLS = 720`` that's 3600 s = 1 hour, which matches the
    longest legitimate transcoding job we currently surface. If the
    constant drifts much below that, real users will see spurious
    early returns. Above it, a malicious client can hold a worker
    longer than we promised — also a regression.
    """
    assert MAX_POLLS == 720, (
        f"MAX_POLLS drifted to {MAX_POLLS}. Update this assertion AND the "
        f"docstring of MAX_POLLS in src/qencode_mcp/dos.py to match the new "
        f"value before merging."
    )
