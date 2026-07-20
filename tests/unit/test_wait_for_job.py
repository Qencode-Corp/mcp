"""L2: wait_for_job — poll to terminal + re-derive each poll (TZ H) +
B-category input validation for timeout / poll-interval edges.

The tool clamps ``poll_interval`` to ``max(poll_interval, 1.0)`` in
``server/tools.py`` — that's a deliberate guard against
"DoS the upstream by polling 1000×/s by mistake". Negative
``timeout_seconds`` makes the deadline ``time.monotonic() + (-N)``
which is already past, so the loop still does one poll (the deadline
check is AFTER the request) and returns the result. These tests pin
both behaviours.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from qencode_mcp import bridge
from qencode_mcp.server import wait_for_job
from tests._support.tool_context import tool_auth_context
from tests.unit._fakes.qencode import FakeQencode

pytestmark = pytest.mark.unit


async def _token(fake: FakeQencode) -> str:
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


# ---------------------------------------------------------------------------
# Happy path / re-derive / timeout — existing coverage
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_polls_until_completed(respx_with_fake) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context():
        with patch("qencode_mcp.server.tools.asyncio.sleep", new_callable=AsyncMock):
            result = await wait_for_job(await _token(fake), timeout_seconds=120)
    assert result["status"] == "completed"


@pytest.mark.asyncio
async def test_rederives_session_token_each_poll(respx_with_fake) -> None:
    _, fake = respx_with_fake
    fake.auto_complete_after_polls = 2
    derive = AsyncMock(wraps=bridge.derive_session_token)
    async with tool_auth_context():
        with (
            patch("qencode_mcp.server.tools.asyncio.sleep", new_callable=AsyncMock),
            patch("qencode_mcp.server.tools.derive_session_token", derive),
        ):
            await wait_for_job(await _token(fake), timeout_seconds=120)
    assert derive.await_count >= 2


@pytest.mark.asyncio
async def test_respects_timeout(respx_with_fake) -> None:
    """Returns the last non-terminal status when ``timeout_seconds`` elapses."""
    _, fake = respx_with_fake
    fake.auto_complete_after_polls = 999  # never completes
    async with tool_auth_context():
        with patch("qencode_mcp.server.tools.asyncio.sleep", new_callable=AsyncMock):
            result = await wait_for_job(
                await _token(fake), timeout_seconds=0.01, poll_interval=1
            )
    assert result["status"] in {"processing", "queued"}


# ---------------------------------------------------------------------------
# Category B — input validation: timeout / poll-interval edges
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_negative_timeout_returns_after_one_poll_no_crash(respx_with_fake) -> None:
    """``timeout_seconds = -5`` makes the deadline immediately past, but
    the deadline check happens AFTER the first poll — so we still get
    one status snapshot back instead of an empty dict / exception.

    Pinning this behaviour: callers occasionally pass negative timeouts
    by accident (off-by-one); they should get the *current* status, not
    a confusing empty result or a ``ValueError``.
    """
    _, fake = respx_with_fake
    fake.auto_complete_after_polls = 999
    async with tool_auth_context():
        with patch("qencode_mcp.server.tools.asyncio.sleep", new_callable=AsyncMock):
            result = await wait_for_job(
                await _token(fake), timeout_seconds=-5, poll_interval=1
            )
    assert result.get("status") in {"processing", "queued"}, result


@pytest.mark.asyncio
async def test_poll_interval_zero_clamped_to_one_second(respx_with_fake) -> None:
    """``poll_interval = 0`` is silently clamped to 1.0 — this is the
    DoS guard in ``server/tools.py::wait_for_job``. The test pins the
    clamp by asserting ``asyncio.sleep`` (the mocked one) is called with
    a value ≥ 1.0 every time, not with 0.
    """
    _, fake = respx_with_fake
    fake.auto_complete_after_polls = 2
    sleep_mock = AsyncMock()
    async with tool_auth_context():
        with patch("qencode_mcp.server.tools.asyncio.sleep", sleep_mock):
            await wait_for_job(
                await _token(fake), timeout_seconds=60, poll_interval=0
            )
    # Every call to sleep used the clamped value, never 0.
    for call in sleep_mock.await_args_list:
        slept = call.args[0]
        assert slept >= 1.0, (
            f"poll_interval=0 leaked through to asyncio.sleep as {slept!r} — "
            f"DoS guard broke. Expected clamp to ≥1.0."
        )


@pytest.mark.asyncio
async def test_poll_interval_zero_is_negative_also_clamped(respx_with_fake) -> None:
    """Same clamp behaviour for negative ``poll_interval``."""
    _, fake = respx_with_fake
    fake.auto_complete_after_polls = 2
    sleep_mock = AsyncMock()
    async with tool_auth_context():
        with patch("qencode_mcp.server.tools.asyncio.sleep", sleep_mock):
            await wait_for_job(
                await _token(fake), timeout_seconds=60, poll_interval=-99
            )
    for call in sleep_mock.await_args_list:
        slept = call.args[0]
        assert slept >= 1.0, f"negative poll_interval not clamped: {slept!r}"


@pytest.mark.asyncio
async def test_poll_interval_greater_than_timeout_still_polls_once(
    respx_with_fake,
) -> None:
    """``poll_interval > timeout_seconds`` is a common composition bug
    (typing seconds vs minutes). We still want one status read back —
    the user typed the SHORT timeout, that's their budget for the call,
    but a single snapshot is more useful than an empty result.
    """
    _, fake = respx_with_fake
    fake.auto_complete_after_polls = 999
    async with tool_auth_context():
        with patch("qencode_mcp.server.tools.asyncio.sleep", new_callable=AsyncMock):
            result = await wait_for_job(
                await _token(fake), timeout_seconds=0.01, poll_interval=60
            )
    assert result.get("status") in {"processing", "queued"}, result
