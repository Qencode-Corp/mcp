"""L2: call-tool instrumentation hook — outcome capture, safety, no latency (QCD-4520)."""

from __future__ import annotations

import json

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from qencode_mcp.config import config
from qencode_mcp.errors import QencodeAPIError, ScopeError, StorageError, ToolFailure
from qencode_mcp.server.app import mcp
from qencode_mcp.usage.emitter import UsageEmitter
from qencode_mcp.usage.instrument import build_call_tool_wrapper, set_emitter
from tests._support.tool_context import tool_auth_context
from tests.unit._fakes.usage_sink import BlockingUsageSink, FakeUsageSink

pytestmark = pytest.mark.unit

_ARGS = {
    "source": "https://example.com/in.mp4",
    "outputs": [{"output": "mp4", "destination": {"url": "s3://b/out.mp4"}}],
}


@pytest.fixture
def tracking_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "USAGE_TRACKING_ENABLED", True)
    monkeypatch.setattr(config, "CLICKHOUSE_DSN", "http://clickhouse.test")
    monkeypatch.setattr(config, "USER_SUB_HASH_SALT", "test-salt")


@pytest.fixture
def emitter_and_sink():
    sink = FakeUsageSink()
    emitter = UsageEmitter(sink, batch_size=10, flush_interval=0.1)
    set_emitter(emitter)
    try:
        yield emitter, sink
    finally:
        set_emitter(None)


def _ok_stub(return_value):
    async def stub(name, arguments):  # noqa: ANN001, ANN202
        return return_value
    return stub


def _raise_stub(exc: BaseException):
    async def stub(name, arguments):  # noqa: ANN001, ANN202
        raise exc
    return stub


async def test_ok_invocation_emits_event_and_returns_value(tracking_on, emitter_and_sink) -> None:
    emitter, sink = emitter_and_sink
    wrapper = build_call_tool_wrapper(mcp, _ok_stub({"task_token": "t"}))
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await wrapper("transcode_video", _ARGS)
    await emitter.aclose()

    assert result == {"task_token": "t"}  # return value unchanged
    assert len(sink.rows) == 1
    row = sink.rows[0]
    assert row["tool_name"] == "transcode_video"
    assert row["tool_kind"] == "write"
    assert row["scope_required"] == "transcoding:write"
    assert row["outcome"] == "ok"
    assert row["error_category"] == ""
    assert row["project_id"] == "test-project"
    assert row["user_sub"] == "test-user"  # raw sub from the JWT, stored verbatim
    assert row["output_formats"] == ["mp4"]
    assert row["source_scheme"] == "https"
    assert row["has_destination"] == 1
    # QCD-4529 additions.
    assert len(row["args_hash"]) == 64  # SHA-256 hex of the args
    assert row["task_token"] == "t"  # captured from the result dict
    assert row["response_bytes"] > 0
    # Debug blobs: source / destination URLs are stored; no error on success.
    assert "example.com/in.mp4" in row["args_json"]
    assert "s3://b/out.mp4" in row["args_json"]
    assert '"task_token":"t"' in row["result_json"]
    assert row["error_message"] == ""


async def test_error_detail_from_validation_error(tracking_on, emitter_and_sink) -> None:
    from qencode_mcp.errors import ValidationError

    emitter, sink = emitter_and_sink
    wrapper = build_call_tool_wrapper(
        mcp, _raise_stub(_wrap(ValidationError("bad scheme", detail="source_scheme")))
    )
    async with tool_auth_context(scopes=["transcoding:write"]):
        with pytest.raises(ToolError):
            await wrapper("transcode_video", _ARGS)
    await emitter.aclose()
    assert sink.rows[0]["error_category"] == "validation"
    assert sink.rows[0]["error_detail"] == "source_scheme"
    assert "bad scheme" in sink.rows[0]["error_message"]
    assert sink.rows[0]["result_json"] == ""


async def test_task_token_from_status_arg(tracking_on, emitter_and_sink) -> None:
    """A status tool with no task_token in the result falls back to the argument."""
    emitter, sink = emitter_and_sink
    wrapper = build_call_tool_wrapper(mcp, _ok_stub({"status": "completed"}))
    async with tool_auth_context(scopes=["transcoding:read"]):
        await wrapper("get_job_status", {"task_token": "job-42"})
    await emitter.aclose()
    assert sink.rows[0]["task_token"] == "job-42"


async def test_user_sub_strips_user_prefix(tracking_on, emitter_and_sink) -> None:
    """The JWT sub arrives as ``user_<id>``; only the bare id is stored."""
    emitter, sink = emitter_and_sink
    wrapper = build_call_tool_wrapper(mcp, _ok_stub({"task_token": "t"}))
    async with tool_auth_context(scopes=["transcoding:write"], sub="user_abc123"):
        await wrapper("transcode_video", _ARGS)
    await emitter.aclose()
    assert sink.rows[0]["user_sub"] == "abc123"


async def test_tool_error_classified(tracking_on, emitter_and_sink) -> None:
    emitter, sink = emitter_and_sink
    wrapper = build_call_tool_wrapper(mcp, _raise_stub(_wrap(ValueError("bad shape"))))
    async with tool_auth_context(scopes=["transcoding:write"]):
        with pytest.raises(ToolError):
            await wrapper("transcode_video", _ARGS)
    await emitter.aclose()
    assert sink.rows[0]["outcome"] == "tool_error"
    assert sink.rows[0]["error_category"] == "validation"


async def test_qencode_api_error_carries_code(tracking_on, emitter_and_sink) -> None:
    emitter, sink = emitter_and_sink
    wrapper = build_call_tool_wrapper(mcp, _raise_stub(_wrap(QencodeAPIError(8))))
    async with tool_auth_context(scopes=["transcoding:write"]):
        with pytest.raises(ToolError):
            await wrapper("transcode_video", _ARGS)
    await emitter.aclose()
    assert sink.rows[0]["outcome"] == "tool_error"
    assert sink.rows[0]["error_category"] == "qencode_api"
    assert sink.rows[0]["qencode_error"] == 8
    assert "Qencode error 8" in sink.rows[0]["error_message"]
    assert sink.rows[0]["result_json"] == ""


async def test_unexpected_exception_classified(tracking_on, emitter_and_sink) -> None:
    emitter, sink = emitter_and_sink
    wrapper = build_call_tool_wrapper(mcp, _raise_stub(_wrap(KeyError("boom"))))
    async with tool_auth_context(scopes=["transcoding:write"]):
        with pytest.raises(ToolError):
            await wrapper("transcode_video", _ARGS)
    await emitter.aclose()
    assert sink.rows[0]["outcome"] == "exception"
    assert sink.rows[0]["error_category"] == "unexpected"


async def test_noop_when_tracking_disabled(emitter_and_sink) -> None:
    """Tracking off (no monkeypatch) → pass-through, nothing emitted."""
    emitter, sink = emitter_and_sink
    assert config.usage_tracking_active is False
    wrapper = build_call_tool_wrapper(mcp, _ok_stub("RESULT"))
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await wrapper("transcode_video", _ARGS)
    await emitter.aclose()
    assert result == "RESULT"
    assert sink.rows == []


async def test_wrapper_never_raises_when_emit_throws(tracking_on) -> None:
    class ExplodingEmitter:
        def emit(self, event):  # noqa: ANN001, ANN202
            raise RuntimeError("emit blew up")

    set_emitter(ExplodingEmitter())
    try:
        wrapper = build_call_tool_wrapper(mcp, _ok_stub("OK"))
        async with tool_auth_context(scopes=["transcoding:write"]):
            # A broken emitter must not surface to the caller.
            assert await wrapper("transcode_video", _ARGS) == "OK"
    finally:
        set_emitter(None)


async def test_hot_path_does_not_await_sink(tracking_on) -> None:
    """The wrapper returns before the sink write completes (no awaited latency)."""
    sink = BlockingUsageSink()
    emitter = UsageEmitter(sink, batch_size=1, flush_interval=0.05)
    set_emitter(emitter)
    try:
        wrapper = build_call_tool_wrapper(mcp, _ok_stub("DONE"))
        async with tool_auth_context(scopes=["transcoding:write"]):
            result = await wrapper("transcode_video", _ARGS)
        # Returned immediately; the sink is still blocked mid-write.
        assert result == "DONE"
        assert sink.rows == []
        sink.release()
        await emitter.aclose()
        assert len(sink.rows) == 1
    finally:
        set_emitter(None)


def _wrap(exc: BaseException) -> ToolError:
    try:
        raise ToolError("Error executing tool transcode_video") from exc
    except ToolError as t:
        return t


async def test_reauth_required_does_not_run_the_tool(tracking_on, emitter_and_sink) -> None:
    emitter, sink = emitter_and_sink
    called = False

    async def stub(name, arguments):  # noqa: ANN001, ANN202
        nonlocal called
        called = True
        return {"hits": []}

    wrapper = build_call_tool_wrapper(mcp, stub)
    async with tool_auth_context(reauth_required=True):
        result = await wrapper("search_qencode_docs", {"query": "hls"})
    await emitter.aclose()

    assert called is False
    assert result.is_error is False
    assert "idle for 30 days" in result.content[0].text
    assert sink.rows[0]["outcome"] == "ok"
    assert sink.rows[0]["error_category"] == ""
    assert sink.rows[0]["tool_name"] == "search_qencode_docs"


async def test_reauth_required_when_tracking_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "USAGE_TRACKING_ENABLED", False)
    monkeypatch.setattr(config, "CLICKHOUSE_DSN", None)
    called = False

    async def stub(name, arguments):  # noqa: ANN001, ANN202
        nonlocal called
        called = True
        return {"hits": []}

    wrapper = build_call_tool_wrapper(mcp, stub)
    async with tool_auth_context(reauth_required=True):
        result = await wrapper("list_jobs", {"task_tokens": ["t"]})
    assert called is False
    assert result.is_error is False
    assert "idle for 30 days" in result.content[0].text


async def test_returned_agent_mistake_is_labelled(tracking_on, emitter_and_sink) -> None:
    """An agent mistake returned as a result stays ``ok`` but is countable."""
    emitter, sink = emitter_and_sink
    wrapper = build_call_tool_wrapper(
        mcp, _ok_stub({"status": "source_unavailable", "error": "HTTP 404", "size_bytes": 0})
    )
    async with tool_auth_context(scopes=["transcoding:write"]):
        await wrapper("download_url_to_bucket", {"source_url": "https://x/y.mp4"})
    await emitter.aclose()
    assert sink.rows[0]["outcome"] == "ok"
    assert sink.rows[0]["error_detail"] == "source_unavailable"


async def test_returned_error_without_status_is_labelled(tracking_on, emitter_and_sink) -> None:
    emitter, sink = emitter_and_sink
    wrapper = build_call_tool_wrapper(mcp, _ok_stub({"error": "rename `format` to `output`"}))
    async with tool_auth_context(scopes=["transcoding:write"]):
        await wrapper("transcode_video", _ARGS)
    await emitter.aclose()
    assert sink.rows[0]["outcome"] == "ok"
    assert sink.rows[0]["error_detail"] == "returned_error"


async def test_job_status_error_flag_is_not_labelled(tracking_on, emitter_and_sink) -> None:
    """A numeric ``error`` (job status payload) is data, not a returned mistake."""
    emitter, sink = emitter_and_sink
    wrapper = build_call_tool_wrapper(mcp, _ok_stub({"status": "error", "error": 1}))
    async with tool_auth_context(scopes=["transcoding:read"]):
        await wrapper("get_job_status", {"task_token": "t"})
    await emitter.aclose()
    assert sink.rows[0]["error_detail"] == ""


# ---------------------------------------------------------------------------
# QCD-5490 (part A): only an allow-list of exceptions reaches the model.
# ---------------------------------------------------------------------------


def _unexpected(name: str, cause: BaseException):  # noqa: ANN202
    from mcp.server.mcpserver.exceptions import UnexpectedToolError

    try:
        raise UnexpectedToolError(f"Error executing tool {name}") from cause
    except UnexpectedToolError as e:
        return e


async def _call_raising(cause: BaseException):  # noqa: ANN202
    # Raise it once so it carries a real ``__traceback__`` like a tool crash does.
    try:
        raise cause
    except BaseException as e:  # noqa: BLE001
        cause = e

    async def stub(name, arguments):  # noqa: ANN001, ANN202
        raise _unexpected(name, cause)

    wrapper = build_call_tool_wrapper(mcp, stub)
    async with tool_auth_context():
        with pytest.raises(ToolError) as raised:
            await wrapper("get_job_status", {"task_token": "t"})
    return raised.value


async def test_unexpected_exception_text_does_not_reach_client(caplog) -> None:
    """A KeyError from inside a tool becomes the generic SDK message (AC-1)."""
    import logging

    from mcp.server.mcpserver.exceptions import UnexpectedToolError

    with caplog.at_level(logging.WARNING, logger="qencode_mcp.usage.instrument"):
        err = await _call_raising(KeyError("session_token"))

    assert isinstance(err, UnexpectedToolError)
    assert str(err) == "Error executing tool get_job_status"
    assert "session_token" not in str(err)
    # ... and the crash is in the log with a traceback.
    records = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert records and "KeyError" in records[0].getMessage()
    assert "Traceback" in records[0].getMessage()


@pytest.mark.parametrize(
    "cause",
    [
        pytest.param(RuntimeError("https://portal.internal/internal/mcp/derive"), id="runtime"),
        pytest.param(
            json.JSONDecodeError("Expecting value", '{"x": "secret"}', 0),
            id="json-decode",
        ),
        pytest.param(
            UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"), id="unicode"
        ),
        pytest.param(TypeError("'NoneType' object is not subscriptable"), id="type"),
    ],
)
async def test_unlisted_exception_types_are_generic(cause: BaseException) -> None:
    err = await _call_raising(cause)
    assert str(err) == "Error executing tool get_job_status"


async def test_internal_portal_path_never_in_client_error() -> None:
    from qencode_mcp.errors import BridgeError

    cause = BridgeError(
        "derive-session-token failed: portal returned HTTP 502",
        detail="derive-session-token failed: 502 upstream https://portal/internal/mcp/x",
    )
    err = await _call_raising(cause)
    assert str(err) == (
        "Error executing tool get_job_status: "
        "derive-session-token failed: portal returned HTTP 502"
    )
    assert "/internal/mcp/" not in str(err)


@pytest.mark.parametrize(
    "cause",
    [
        pytest.param(ValueError("source must start with https://"), id="value"),
        pytest.param(QencodeAPIError(19), id="qencode-api"),
        pytest.param(ToolFailure("x failed."), id="failure"),
        pytest.param(ScopeError("missing scope"), id="scope"),
        pytest.param(StorageError("bucket missing", code="c"), id="storage"),
    ],
)
async def test_expected_exception_text_is_kept(cause: BaseException) -> None:
    err = await _call_raising(cause)
    assert str(err) == f"Error executing tool get_job_status: {cause}"
