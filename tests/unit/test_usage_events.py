"""L2: usage event model — classification, salted hash, serialization (QCD-4520)."""

from __future__ import annotations

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from qencode_mcp.errors import (
    AuthContextError,
    BridgeError,
    LivestreamError,
    QencodeAPIError,
    ScopeError,
    StorageError,
    ValidationError,
)
from qencode_mcp.usage.events import (
    ErrorCategory,
    Outcome,
    UsageEvent,
    classify_exception,
    hash_user_sub,
)

pytestmark = pytest.mark.unit


def _wrap(exc: BaseException) -> ToolError:
    """Reproduce MCPServer's ``ToolError(...) from original`` wrapping."""
    try:
        raise ToolError("Error executing tool x") from exc
    except ToolError as t:
        return t


def test_classify_none_is_ok() -> None:
    assert classify_exception(None) == (Outcome.OK, ErrorCategory.NONE, 0, "")


@pytest.mark.parametrize(
    ("exc", "outcome", "category", "code", "detail"),
    [
        (QencodeAPIError(8), Outcome.TOOL_ERROR, ErrorCategory.QENCODE_API, 8, ""),
        (ScopeError("required scope missing: x"), Outcome.TOOL_ERROR, ErrorCategory.SCOPE, 0, ""),
        (BridgeError("derive-session-token failed"),
         Outcome.TOOL_ERROR, ErrorCategory.BRIDGE, 0, ""),
        (AuthContextError("missing authenticated user context"),
         Outcome.TOOL_ERROR, ErrorCategory.AUTH, 0, ""),
        (StorageError("storage list_objects failed (404) [bucket_not_found]: nope",
                      code="bucket_not_found", status=404),
         Outcome.TOOL_ERROR, ErrorCategory.STORAGE, 0, "bucket_not_found"),
        (StorageError("storage list_buckets failed (502): Bad Gateway"),
         Outcome.TOOL_ERROR, ErrorCategory.STORAGE, 0, ""),
        (LivestreamError(
            "livestream start_live_stream failed (406) [live_api_error]: already started",
            code="live_api_error", status=406, detail="already started",
        ), Outcome.TOOL_ERROR, ErrorCategory.LIVE, 0, "live_api_error"),
        (ValueError("bad shape"), Outcome.TOOL_ERROR, ErrorCategory.VALIDATION, 0, ""),
        (ValidationError("bad scheme", detail="source_scheme"),
         Outcome.TOOL_ERROR, ErrorCategory.VALIDATION, 0, "source_scheme"),
        (KeyError("boom"), Outcome.EXCEPTION, ErrorCategory.UNEXPECTED, 0, ""),
        (TypeError("nope"), Outcome.EXCEPTION, ErrorCategory.UNEXPECTED, 0, ""),
    ],
)
def test_classify_typed_exceptions(exc, outcome, category, code, detail) -> None:
    # Both the raw exception and the MCPServer-wrapped form classify identically.
    assert classify_exception(exc) == (outcome, category, code, detail)
    assert classify_exception(_wrap(exc)) == (outcome, category, code, detail)


@pytest.mark.parametrize(
    ("msg", "category"),
    [
        ("required scope missing: transcoding:write", ErrorCategory.SCOPE),
        ("derive-session-token failed: 502 upstream", ErrorCategory.BRIDGE),
        ("missing authenticated user context", ErrorCategory.AUTH),
        ("token is missing required claims (sub / qencode.project_id)", ErrorCategory.AUTH),
    ],
)
def test_classify_plain_runtimeerror_fallback(msg, category) -> None:
    """A plain RuntimeError (no typed subclass) still maps via message prefix."""
    assert classify_exception(RuntimeError(msg)) == (Outcome.TOOL_ERROR, category, 0, "")


def test_classify_unknown_runtimeerror_is_exception() -> None:
    assert classify_exception(RuntimeError("something weird")) == (
        Outcome.EXCEPTION,
        ErrorCategory.UNEXPECTED,
        0,
        "",
    )


def test_hash_user_sub_stable_and_salted() -> None:
    h1 = hash_user_sub("user-1", "salt")
    h2 = hash_user_sub("user-1", "salt")
    assert h1 == h2 and len(h1) == 64
    assert hash_user_sub("user-1", "other-salt") != h1
    assert hash_user_sub("user-2", "salt") != h1


@pytest.mark.parametrize(("sub", "salt"), [("u", None), ("u", ""), (None, "s"), ("", "s")])
def test_hash_user_sub_empty_without_material(sub, salt) -> None:
    assert hash_user_sub(sub, salt) == ""


def test_to_json_row_shape() -> None:
    ev = UsageEvent(
        tool_name="transcode_video",
        user_sub="user-1",
        output_formats=["mp4"],
        has_destination=1,
        error_detail="source_scheme",
        response_bytes=42,
        args_hash="deadbeef",
        task_token="tok-1",
        user_agent_raw="claude-ai/1.0",
    )
    row = ev.to_json_row()
    # 30 columns, matching the tool_usage DDL.
    assert len(row) == 30
    assert row["tool_name"] == "transcode_video"
    assert row["user_sub"] == "user-1"  # raw sub, stored verbatim
    assert row["output_formats"] == ["mp4"]
    assert row["error_detail"] == "source_scheme"
    assert row["response_bytes"] == 42
    assert row["args_hash"] == "deadbeef"
    assert row["task_token"] == "tok-1"
    assert row["user_agent_raw"] == "claude-ai/1.0"
    assert row["args_json"] == ""
    assert row["result_json"] == ""
    assert row["error_message"] == ""
    # event_time is a millisecond-precision string, not a datetime object.
    assert isinstance(row["event_time"], str)
    assert row["event_time"][4] == "-" and row["event_time"][10] == " "
    assert row["event_time"].count(".") == 1 and len(row["event_time"].split(".")[1]) == 3
