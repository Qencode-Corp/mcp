"""L2: get_job_status — read path + idempotency + B-category input validation.

docs/testing.md §"Test categories" — Category B (Input validation): pin
the OBSERVED behaviour for boundary inputs (empty string, control
characters, wrong type). Empty / whitespace-only ``task_token`` is
rejected locally (no ``/v1/status`` call) and returned as a status
payload with ``error: 13``. Other malformed tokens are passed straight
to ``/v1/status``, which echoes back ``error: 13`` (unknown task).

Note: the JSON-RPC ``inputSchema`` rejection of wrong-type ``task_token``
(int instead of string) is covered in
``tests/protocol/test_tools_invocation.py::test_invalid_args_rejected_by_input_schema``
— this file exercises the in-process tool function directly, where
Python is duck-typed and types reach the wire as form-encoded strings.
"""

from __future__ import annotations

import json

import pytest
from jsonschema import Draft202012Validator

from qencode_mcp.server import fetch_job_result, get_job_status
from qencode_mcp.server.tool_output_schemas import TOOL_OUTPUT_SCHEMAS
from tests._support.tool_context import tool_auth_context
from tests.unit._fakes.qencode import JobStatus

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Happy path + idempotency (TZ F)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_returns_status_and_is_idempotent(respx_with_fake) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context():
        token = fake.handle("/v1/create_task", {"token": "fake-qencode-session-token"})[1][
            "task_token"
        ]
        fake.set_job_status(token, JobStatus.COMPLETED, percent=100)
        fake.calls.clear()
        first = await get_job_status(token)
        second = await get_job_status(token)

    assert first["status"] == "completed"
    assert first == second
    assert fake.calls[0].data["task_tokens"] == token


# ---------------------------------------------------------------------------
# Completed-job artifacts: analysis outputs deliver a file, not a video
# ---------------------------------------------------------------------------


async def _poll_until_completed(token: str, *, limit: int = 5) -> dict:
    for _ in range(limit):
        status = await get_job_status(token)
        if status["status"] == "completed":
            return status
    raise AssertionError(f"job {token} did not complete within {limit} polls")


@pytest.mark.asyncio
async def test_completed_analysis_job_carries_a_readable_result_file(respx_with_fake) -> None:
    """A finished ``video_intelligence`` job points at a file that can be read.

    The real API gives an analysis job no video at all: the answer is a file
    named in ``texts[].storage.names``, and ``meta`` is all-``null``. When the
    fake instead returned an .mp4 with an empty ``texts[]``, an agent had every
    reason to conclude the analysis had not run — a state production cannot
    produce, and one that cost us a false L4 failure. Pin both halves: the
    pointer is there, and joining folder + name reaches the real bytes.
    """
    _, fake = respx_with_fake
    async with tool_auth_context():
        token = fake.handle("/v1/create_task", {"token": "fake-qencode-session-token"})[1][
            "task_token"
        ]
        query = {
            "source": "https://example.com/in.mp4",
            "format": [{"output": "video_intelligence", "mode": "categorization"}],
        }
        fake.handle("/v1/start_encode2", {"task_token": token, "query": json.dumps(query)})
        status = await _poll_until_completed(token)

        assert status["videos"] == []
        entry = status["texts"][0]
        name = entry["storage"]["names"]["json"]
        assert name == "categorization.json"
        result = await fetch_job_result(f"{entry['url']}/{name}")

    assert entry["meta"] == {"categories": None, "result": None}
    assert result["result_json"]["categories"][0]["name"] == "Nature & Travel"


@pytest.mark.asyncio
async def test_completed_transcode_job_still_carries_only_a_video(respx_with_fake) -> None:
    """Control for the case above: a plain mp4 job is unchanged (video, no texts)."""
    _, fake = respx_with_fake
    async with tool_auth_context():
        token = fake.handle("/v1/create_task", {"token": "fake-qencode-session-token"})[1][
            "task_token"
        ]
        query = {"source": "https://example.com/in.mp4", "format": [{"output": "mp4"}]}
        fake.handle("/v1/start_encode2", {"task_token": token, "query": json.dumps(query)})
        status = await _poll_until_completed(token)

    assert status["texts"] == []
    assert status["videos"][0]["url"].endswith(".mp4")


# ---------------------------------------------------------------------------
# Category B — input validation (parameterised edge-case table)
# ---------------------------------------------------------------------------


# (label, task_token, expected_error_marker_in_status)
#
# All inputs in this table reach the upstream API as a form-encoded string;
# the fake responds with the same shape the real Qencode API would —
# ``status: "error", error: 13`` for an unknown / malformed token. Pinning
# the error marker (rather than just "didn't crash") means we'd notice if
# the upstream contract changed shape upstream.
_INVALID_TOKENS = [
    # Control characters — newline could be a header-injection vector at
    # an HTTP boundary; here we verify httpx form-encodes them safely
    # (URL-encoded → upstream rejects gracefully) instead of corrupting the
    # request line.
    pytest.param("token\nwith\nnewlines", "control_chars_newlines", id="newlines"),
    pytest.param("token\twith\ttabs", "control_chars_tabs", id="tabs"),
    pytest.param("token\x00with\x00nuls", "control_chars_nuls", id="nuls"),
    # Very long token (just over the longest fake-task-* shape).
    pytest.param("x" * 4096, "oversize", id="oversize_4k"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(("task_token", "_label"), _INVALID_TOKENS)
async def test_invalid_task_token_surfaces_status_error_not_crash(
    respx_with_fake, task_token: str, _label: str
) -> None:
    """All boundary-shaped tokens reach the upstream and come back with
    ``error: 13`` — they do NOT raise, crash the loop, or leak the token
    into a Python ``KeyError`` traceback. This pins the "API is the
    validation layer" contract.
    """
    _, fake = respx_with_fake
    async with tool_auth_context():
        result = await get_job_status(task_token)

    # Fake's _status() returns status="error", error=13 for unknown tokens.
    assert result.get("status") == "error", result
    assert result.get("error") == 13, result


@pytest.mark.asyncio
@pytest.mark.parametrize("task_token", ["", "   "], ids=["empty", "whitespace"])
async def test_empty_task_token_does_not_hit_api(
    respx_with_fake, task_token: str
) -> None:
    """Blank tokens are rejected locally — ChatGPT was calling with ``\"\"``."""
    _, fake = respx_with_fake
    async with tool_auth_context():
        result = await get_job_status(task_token)

    assert result["status"] == "error"
    assert result["error"] == 13
    assert "required" in result["error_description"]
    assert all(c.path != "/v1/status" for c in fake.calls)


# ---------------------------------------------------------------------------
# Regression: numeric-serialisation quirk in the upstream /v1/status response
# ---------------------------------------------------------------------------
#
# Captured from the live QA API for a completed job (task 5d7f7203…): the
# ``/v1/status`` response carries several numeric-MEANING fields that are
# serialised as JSON STRINGS, plus several fields that are not documented at
# top level in the official schema digest but are present on the wire:
#
#   percent      -> JSON number  (100)
#   duration     -> JSON string  ("5.759")
#   source_size  -> JSON string  ("2.71626")   <- the value that originally
#                                                  surfaced in the client
#                                                  validation error; it is
#                                                  source_size, NOT percent.
#   api_version  -> JSON string  ("v1")
#   status_url   -> JSON string
#   warnings/images/audios/texts -> arrays
#
# Two distinct bugs this pins against:
#   1. The output schema used to be a CLOSED object (additionalProperties:
#      false), so duration/source_size/api_version/status_url/etc. were
#      rejected outright — MCP structuredContent validation failed on every
#      completed-job response.
#   2. duration/source_size were then declared number-only, so the string
#      serialisation still failed.
#
# The fake (tests/unit/_fakes/qencode.py) mirrors the captured shape; this
# test asserts the real string fields AND that the declared output schema
# accepts the whole response.


@pytest.mark.asyncio
async def test_completed_status_real_shape_passes_output_schema(
    respx_with_fake,
) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context():
        token = fake.handle("/v1/create_task", {"token": "fake-qencode-session-token"})[1][
            "task_token"
        ]
        fake.set_job_status(token, JobStatus.COMPLETED, percent=100)
        result = await get_job_status(token)

    assert result["status"] == "completed", result
    # percent is numeric on the terminal edge — the earlier "percent is a
    # string" hypothesis was wrong.
    assert isinstance(result["percent"], int), result
    # The fields that genuinely arrive as numeric-looking STRINGS:
    assert isinstance(result["duration"], str), (
        f"`duration` must arrive as a string to mirror the upstream quirk — "
        f"got {type(result['duration']).__name__} ({result['duration']!r})"
    )
    assert isinstance(result["source_size"], str), (
        f"`source_size` must arrive as a string to mirror the upstream quirk — "
        f"got {type(result['source_size']).__name__} ({result['source_size']!r})"
    )
    # The whole point: the declared output schema accepts this real shape,
    # including the previously-unmodelled passthrough fields.
    Draft202012Validator(TOOL_OUTPUT_SCHEMAS["get_job_status"]).validate(result)


def test_in_flight_status_with_null_output_arrays_is_normalised() -> None:
    """Upstream null arrays are coerced to [] before MCP output validation."""
    from qencode_mcp.server.tools import _normalize_status_payload

    in_flight = {
        "status": "processing",
        "percent": 10,
        "error": 0,
        "images": None,
        "videos": None,
        "audios": None,
        "texts": None,
        "warnings": None,
    }
    normalised = _normalize_status_payload(in_flight)
    assert normalised["images"] == []
    assert normalised["videos"] == []
    Draft202012Validator(TOOL_OUTPUT_SCHEMAS["get_job_status"]).validate(normalised)


@pytest.mark.asyncio
async def test_wrong_type_task_token_does_not_silently_return_success(
    respx_with_fake,
) -> None:
    """Passing a non-string type at the in-process call site does NOT
    silently coerce-and-succeed.

    On the WIRE this case is blocked by the JSON-RPC inputSchema (see
    ``tests/protocol/test_tools_invocation.py::test_invalid_args_rejected_by_input_schema``).
    In-process, the client's ``statuses.get(task_token, body)`` lookup
    uses the int key, misses the string-keyed dict, and falls through
    to returning the OUTER ``{error: 0, statuses: {…}}`` envelope.
    That envelope has no ``status`` field, which is the agent-observable
    signal "something went wrong" — pin that no ``status: "completed"``
    leaks for a wrong-type token.

    If a future refactor adds an explicit ``isinstance(task_token, str)``
    guard or normalises the dict lookup, this test still passes (the
    error pathway becomes clearer, not weaker).
    """
    _, _fake = respx_with_fake
    async with tool_auth_context():
        result = await get_job_status(12345)  # type: ignore[arg-type]

    # We tolerate either of the two failure shapes that the connector
    # can produce here, but we REJECT a silent "looks fine" result.
    looks_terminal = result.get("status") in {"completed", "failed", "error"}
    has_inner_error_marker = result.get("error") == 13
    has_outer_envelope = "statuses" in result and result.get("error") == 0
    assert has_inner_error_marker or has_outer_envelope, (
        f"non-string task_token returned an unrecognised shape that an agent "
        f"could mistake for success: {result!r}"
    )
    # Most important invariant: never a completed status for a junk token.
    if looks_terminal:
        assert result.get("status") == "error", (
            f"non-string task_token returned status={result.get('status')!r} — "
            f"agent would treat as job-done: {result!r}"
        )


# ---------------------------------------------------------------------------
# Failed job: the API says "completed" with error=1; the error flag wins
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_completed_with_error_flag_reports_error(respx_with_fake) -> None:
    """``status: "completed"`` + ``error: 1`` (e.g. source URL 404) is a failed job.

    A client that reads only ``status`` must not see a failed job as done, and
    the result must agree with ``list_jobs`` for the same token.
    """
    _, fake = respx_with_fake
    async with tool_auth_context():
        token = fake.handle("/v1/create_task", {"token": "fake-qencode-session-token"})[1][
            "task_token"
        ]
        fake.set_job_status(
            token,
            JobStatus.COMPLETED,
            percent=100,
            error=1,
            error_description="source returned 404",
        )
        result = await get_job_status(token)

    assert result["status"] == "error", result
    assert result["upstream_status"] == "completed", result
    assert result["error"] == 1, result
    assert "source returned 404" in result["error_description"], result
    Draft202012Validator(TOOL_OUTPUT_SCHEMAS["get_job_status"]).validate(result)


@pytest.mark.asyncio
async def test_completed_without_error_flag_is_unchanged(respx_with_fake) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context():
        token = fake.handle("/v1/create_task", {"token": "fake-qencode-session-token"})[1][
            "task_token"
        ]
        fake.set_job_status(token, JobStatus.COMPLETED, percent=100)
        result = await get_job_status(token)

    assert result["status"] == "completed", result
    assert "upstream_status" not in result, result


@pytest.mark.asyncio
async def test_in_flight_with_error_flag_keeps_its_status(respx_with_fake) -> None:
    """Only ``completed`` + error is rewritten; a running job is not called failed."""
    _, fake = respx_with_fake
    async with tool_auth_context():
        token = fake.handle("/v1/create_task", {"token": "fake-qencode-session-token"})[1][
            "task_token"
        ]
        fake.set_job_status(token, JobStatus.PROCESSING, percent=40, error=1)
        result = await get_job_status(token)

    assert result["status"] == "processing", result
    assert "upstream_status" not in result, result
