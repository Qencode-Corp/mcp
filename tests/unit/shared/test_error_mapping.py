"""L2-D: Qencode → MCP error mapping table (1 test per row + secret-leak guard).

docs/testing.md §"Test categories" — Category D (Error mapping): the
table is exercised through TWO read-entry points (``get_job_status``,
``wait_for_job``) and TWO write-entry points (``transcode_video``,
``start_encode2_raw``) so we prove the mapping is identical regardless
of which tool the agent picked. The full row-by-row table runs via
the two main entry points (``get_job_status`` for /v1/status, and
``transcode_video`` for /v1/create_task); a small "smoke spread" near
the bottom of this file re-exercises a few of those rows through
``start_encode2_raw`` and ``wait_for_job`` to catch any mapping drift
between entry points.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from qencode_mcp.errors import QencodeAPIError
from qencode_mcp.server import (
    get_job_status,
    start_encode2_raw,
    transcode_video,
    wait_for_job,
)
from tests._support.tool_context import tool_auth_context

pytestmark = pytest.mark.unit

_SECRET = "sk_leaked_secret_123"
_STATUS = "/v1/status"


def _queue_http(path: str, status: int, body: dict[str, Any] | None = None, **kw):
    def _enqueue(fake) -> None:
        fake.queue_http(path, status_code=status, json_body=body, **kw)

    return _enqueue


async def _read_call(fake) -> None:
    fake.handle("/v1/create_task", {"token": "fake-qencode-session-token"})
    fake.calls.clear()
    async with tool_auth_context():
        await get_job_status("fake-task-x")


async def _write_call(fake) -> None:
    async with tool_auth_context(scopes=["transcoding:write"]):
        await transcode_video(
            f"https://example.com/v.mp4?token={_SECRET}",
            [{"output": "mp4"}],
        )


_LEAKY = {"error": 1, "message": _SECRET}

# (label, queue_fn, runner_fn, expected_exc) — single row per TZ error table.
_CASES = [
    ("http_400_validation", _queue_http(_STATUS, 400, _LEAKY), _read_call, httpx.HTTPStatusError),
    ("http_401_unauthorized", _queue_http(_STATUS, 401, _LEAKY), _read_call, httpx.HTTPStatusError),
    ("http_403_forbidden", _queue_http(_STATUS, 403, _LEAKY), _read_call, httpx.HTTPStatusError),
    ("http_404_not_found", _queue_http(_STATUS, 404, _LEAKY), _read_call, httpx.HTTPStatusError),
    ("http_409_terminal", _queue_http(_STATUS, 409, _LEAKY), _read_call, httpx.HTTPStatusError),
    (
        "http_429_rate_limited",
        _queue_http(_STATUS, 429, _LEAKY, headers={"Retry-After": "1"}),
        _read_call,
        httpx.HTTPStatusError,
    ),
    ("http_500_server_error", _queue_http(_STATUS, 500, _LEAKY), _read_call, httpx.HTTPStatusError),
    (
        "api_error_in_200_body",
        lambda f: f.queue_error("/v1/create_task", error_code=11, message=_SECRET),
        _write_call,
        QencodeAPIError,
    ),
    (
        "malformed_json_body",
        lambda f: f.queue_http(_STATUS, status_code=200, text=f"not-json {_SECRET}"),
        _read_call,
        ValueError,  # httpx.json() raises JSONDecodeError (subclass of ValueError)
    ),
    (
        "empty_body",
        lambda f: f.queue_http(_STATUS, status_code=200, text=""),
        _read_call,
        ValueError,
    ),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("label", "queue_fn", "runner", "expected_exc"),
    _CASES,
    ids=[c[0] for c in _CASES],
)
async def test_error_table_row(respx_with_fake, label, queue_fn, runner, expected_exc) -> None:
    _, fake = respx_with_fake
    queue_fn(fake)
    with pytest.raises(expected_exc) as exc:
        await runner(fake)
    assert _SECRET not in str(exc.value), f"{label}: secret leaked into exception text"


@pytest.mark.asyncio
async def test_network_error_retried_once(respx_with_fake) -> None:
    """Connector retries RemoteProtocolError once with a 500 ms delay (CLAUDE.md invariant)."""
    from unittest.mock import AsyncMock, patch

    _, fake = respx_with_fake
    fake.queue_http("/v1/create_task", raise_exc=httpx.RemoteProtocolError("dropped"))
    with patch("qencode_mcp.client.asyncio.sleep", new_callable=AsyncMock) as sleep:
        async with tool_auth_context(scopes=["transcoding:write"]):
            result = await transcode_video("https://example.com/v.mp4", [{"output": "mp4"}])
    assert result["task_token"]
    sleep.assert_awaited_once()


@pytest.mark.asyncio
async def test_connection_refused_propagates_after_retry(respx_with_fake) -> None:
    _, fake = respx_with_fake
    fake.queue_http("/v1/create_task", raise_exc=httpx.ConnectError("refused"))
    fake.queue_http("/v1/create_task", raise_exc=httpx.ConnectError("refused"))
    with pytest.raises(httpx.ConnectError):
        await _write_call(fake)


# ---------------------------------------------------------------------------
# Cross-entry-point smoke: same mapping rules apply to ``start_encode2_raw``
# and ``wait_for_job``. Failing here would mean we have TWO error mapping
# implementations that drifted — a class of bug Category D specifically
# guards against.
# ---------------------------------------------------------------------------


async def _start_encode2_raw_call(fake) -> None:
    """``start_encode2_raw`` exercises the same /v1/create_task code path
    as ``transcode_video`` but skips the local _validate_outputs_shape /
    _validate_source guards — useful for routing API-side errors directly.
    """
    async with tool_auth_context(scopes=["transcoding:write"]):
        await start_encode2_raw(
            {
                "query": {
                    "source": f"https://example.com/v.mp4?token={_SECRET}",
                    "format": [{"output": "mp4"}],
                }
            }
        )


async def _wait_for_job_call(fake) -> None:
    """``wait_for_job`` re-derives + polls /v1/status; mapping must mirror
    ``get_job_status`` row-for-row.
    """
    fake.handle("/v1/create_task", {"token": "fake-qencode-session-token"})
    fake.calls.clear()
    async with tool_auth_context():
        with patch("qencode_mcp.server.tools.asyncio.sleep", new_callable=AsyncMock):
            await wait_for_job("fake-task-x", timeout_seconds=5, poll_interval=1)


# Pick three representative rows of the table — one HTTP-status row, one
# in-band 200/error row, one malformed body — and prove they map identically
# when hit via the alternate entry point. Smaller than the full sweep above
# because it's about "no drift between entry points", not "every row works".
_SPREAD_CASES = [
    # start_encode2_raw → /v1/create_task path: HTTP 500, leaky body.
    (
        "start_encode2_raw__http_500",
        lambda f: f.queue_http("/v1/create_task", status_code=500, json_body=_LEAKY),
        _start_encode2_raw_call,
        httpx.HTTPStatusError,
    ),
    # start_encode2_raw → /v1/create_task path: in-band API error, leaky message.
    (
        "start_encode2_raw__api_error_in_200_body",
        lambda f: f.queue_error("/v1/create_task", error_code=11, message=_SECRET),
        _start_encode2_raw_call,
        QencodeAPIError,
    ),
    # wait_for_job → /v1/status path: HTTP 500, leaky body. Same row as
    # get_job_status::http_500_server_error above — proves the polling
    # loop in wait_for_job doesn't swallow the error.
    (
        "wait_for_job__http_500",
        _queue_http(_STATUS, 500, _LEAKY),
        _wait_for_job_call,
        httpx.HTTPStatusError,
    ),
    # wait_for_job → /v1/status path: malformed JSON. Mirrors
    # get_job_status::malformed_json_body — pin that the poll loop
    # surfaces the parse error instead of looping forever on bad bodies.
    (
        "wait_for_job__malformed_json",
        lambda f: f.queue_http(_STATUS, status_code=200, text=f"not-json {_SECRET}"),
        _wait_for_job_call,
        ValueError,
    ),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("label", "queue_fn", "runner", "expected_exc"),
    _SPREAD_CASES,
    ids=[c[0] for c in _SPREAD_CASES],
)
async def test_error_mapping_consistent_across_entry_points(
    respx_with_fake, label, queue_fn, runner, expected_exc
) -> None:
    """Same mapping must apply regardless of which tool called the API."""
    _, fake = respx_with_fake
    queue_fn(fake)
    with pytest.raises(expected_exc) as exc:
        await runner(fake)
    assert _SECRET not in str(exc.value), (
        f"{label}: secret leaked into exception text — entry-point-specific "
        f"sanitisation drift?"
    )
