"""The ``MCPServer.call_tool`` instrumentation hook + emitter lifecycle (QCD-4520).

This is the single choke point that ties the package together (the spec's
preferred "call-tool hook", chosen over a per-tool decorator — see the step-1
deviation notes). It:

1. Replaces ``mcp.call_tool`` on the instance. In mcp 2.x the low-level
   handler calls ``self.call_tool(...)`` on each request, so an instance
   attribute is enough (and the v1 ``_mcp_server.call_tool(...)``
   re-register path is gone). The wrapper also binds the live ``Context``
   so helpers can still call ``mcp.get_context()``.

2. Owns a module-level :class:`~.emitter.UsageEmitter` singleton, started and
   flushed by a Starlette lifespan we splice onto the app.

Hard requirement (spec): the wrapper must never change tool behavior, add
latency to the response path, or raise. It measures in a ``try/finally``,
re-raises the original exception, and hands a fully-built event to the
fire-and-forget emitter. Everything analytics-related is wrapped so a bug
here can never surface to the caller.

When ``config.usage_tracking_active`` is False the wrapper degrades to a
straight pass-through to the original handler.
"""

from __future__ import annotations

import contextlib
import inspect
import json
import time
from typing import TYPE_CHECKING, Any

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver.exceptions import ToolError as SdkToolError
from mcp.server.mcpserver.exceptions import UnexpectedToolError

from ..config import config
from ..secrets_filter import redact_known_secrets
from .descriptors import extract_descriptors, hash_arguments
from .emitter import UsageEmitter
from .events import UsageEvent, classify_exception, hash_user_sub
from .payloads import format_error_message, serialize_args_json, serialize_result_json

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

# Module-level singleton so the lifespan (start/flush) and the hook (emit)
# share one instance.
_emitter: UsageEmitter | None = None

# tool_kind (from annotations) → the scope the tool enforces.
_KIND_SCOPE = {"write": "transcoding:write", "read": "transcoding:read", "local": ""}


def get_emitter() -> UsageEmitter | None:
    return _emitter


def set_emitter(emitter: UsageEmitter | None) -> None:
    """Test seam: inject (or clear) the singleton without touching lifespan."""
    global _emitter
    _emitter = emitter


def _build_sink():
    from .sink import ClickHouseSink

    # A CA-cert path (when set) takes precedence over the verify bool.
    verify: bool | str = config.CLICKHOUSE_CA_CERT or config.CLICKHOUSE_TLS_VERIFY
    return ClickHouseSink(
        config.CLICKHOUSE_DSN or "",
        config.CLICKHOUSE_TABLE,
        timeout=config.CLICKHOUSE_TIMEOUT,
        async_insert=config.CLICKHOUSE_ASYNC_INSERT,
        verify=verify,
    )


async def start_usage() -> None:
    """Build (once) and start the emitter. No-op when tracking is inactive."""
    global _emitter
    if not config.usage_tracking_active:
        return
    if _emitter is None:
        _emitter = UsageEmitter(
            _build_sink(),
            batch_size=config.USAGE_BATCH_SIZE,
            flush_interval=config.USAGE_FLUSH_INTERVAL,
            queue_max=config.USAGE_QUEUE_MAX,
        )
    _emitter.start()


async def stop_usage() -> None:
    """Drain and close the emitter (graceful flush on shutdown)."""
    global _emitter
    if _emitter is not None:
        await _emitter.aclose()
        _emitter = None


def install_usage_instrumentation(mcp_instance: MCPServer) -> None:
    """Install the call-tool hook + lifespan on an MCPServer instance (idempotent).

    Must be called AFTER the OAuth-hints wrapper but BEFORE ``install_dos_limits``
    in ``server/app.py``: we splice a lifespan onto the Starlette app, and the
    DoS layer wraps that app in a non-Starlette ASGI middleware.
    """
    if getattr(mcp_instance, "_qencode_usage_installed", False):
        return

    wrapper = build_call_tool_wrapper(mcp_instance, mcp_instance.call_tool)
    mcp_instance.call_tool = wrapper  # type: ignore[method-assign]
    _install_lifespan(mcp_instance)
    mcp_instance._qencode_usage_installed = True  # type: ignore[attr-defined]


def build_call_tool_wrapper(mcp_instance: MCPServer, original_call_tool):  # noqa: ANN201
    """Return the instrumented call-tool coroutine wrapping ``original_call_tool``.

    Extracted so it can be unit-tested against a stub ``original_call_tool``
    without the transport. Contract: identical return value, original
    exception re-raised, one fire-and-forget event on the way out, and a
    straight pass-through when tracking is inactive.

    The live mcp 2.x ``Context`` is bound for the duration of the call so
    ``mcp.get_context()`` (and host-gate helpers) still work.
    """
    from ..server.request_context import bind_request_context, reset_request_context

    async def call_tool_with_usage(
        name: str, arguments: dict[str, Any], context: Any = None
    ):
        token = bind_request_context(context)
        try:
            if not config.usage_tracking_active:
                return await _invoke_original(original_call_tool, name, arguments, context)
            started = time.perf_counter()
            exc: BaseException | None = None
            result: Any = None
            try:
                result = await _invoke_original(original_call_tool, name, arguments, context)
                return result
            except BaseException as e:  # noqa: BLE001 - recorded then re-raised
                exc = e
                raise
            finally:
                _safe_emit(mcp_instance, name, arguments, result, exc, started)
        finally:
            reset_request_context(token)

    return call_tool_with_usage


async def _invoke_original(original_call_tool, name: str, arguments: dict[str, Any], context: Any):
    """Call the wrapped handler. Test stubs still take only ``(name, arguments)``."""
    try:
        params = inspect.signature(original_call_tool).parameters
    except (TypeError, ValueError):
        params = {}
    accepts_context = (
        "context" in params
        or len(params) >= 3
        or any(
            p.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
            for p in params.values()
        )
    )
    try:
        if accepts_context:
            return await original_call_tool(name, arguments, context)
        return await original_call_tool(name, arguments)
    except UnexpectedToolError as exc:
        # mcp 2.x hides the original message for anything that is not
        # ToolError. Our tools still raise ValueError / QencodeAPIError as
        # expected failures — restore the v1 isError text for the client.
        cause = exc.__cause__
        if cause is None:
            raise
        wrapped = SdkToolError(f"Error executing tool {name}: {cause}")
        raise wrapped from cause


def _install_lifespan(mcp_instance: MCPServer) -> None:
    """Splice usage start/stop around the existing Starlette lifespan."""
    original_app_factory = mcp_instance.streamable_http_app

    def factory(*args, **kwargs):  # noqa: ANN202
        app = original_app_factory(*args, **kwargs)
        previous = app.router.lifespan_context

        @contextlib.asynccontextmanager
        async def lifespan(scope_app):  # noqa: ANN001, ANN202
            await start_usage()
            try:
                async with previous(scope_app):
                    yield
            finally:
                await stop_usage()

        app.router.lifespan_context = lifespan
        return app

    mcp_instance.streamable_http_app = factory  # type: ignore[method-assign]


def _safe_emit(
    mcp_instance: MCPServer,
    name: str,
    arguments: dict[str, Any],
    result: Any,
    exc: BaseException | None,
    started: float,
) -> None:
    """Build and enqueue the event, swallowing any error. Never on hot path."""
    emitter = _emitter
    if emitter is None:
        return
    try:
        duration_ms = int((time.perf_counter() - started) * 1000)
        emitter.emit(_build_event(mcp_instance, name, arguments, result, exc, duration_ms))
    except Exception:  # pragma: no cover - telemetry must never break a call
        return


def _build_event(
    mcp_instance: MCPServer,
    name: str,
    arguments: dict[str, Any],
    result: Any,
    exc: BaseException | None,
    duration_ms: int,
) -> UsageEvent:
    outcome, category, qencode_error, error_detail = classify_exception(exc)
    _, project_id, sub = _identity()
    kind = _tool_kind(mcp_instance, name)
    desc = extract_descriptors(name, arguments)
    client_name, client_version, protocol_version = _client_info(mcp_instance)
    session_hash = _session_hash(mcp_instance)
    task_token, response_bytes = _result_facts(result)
    return UsageEvent(
        tool_name=name,
        tool_kind=kind,
        environment=config.ENVIRONMENT,
        instance_id=config.MCP_INSTANCE_ID,
        project_id=_redact(project_id),
        # Raw sub from the JWT, stored verbatim (not hashed). NOT run through
        # _redact so the identifier is preserved as-is.
        user_sub=sub,
        scope_required=_KIND_SCOPE.get(kind, ""),
        outcome=outcome.value,
        error_category=category.value,
        error_detail=error_detail,
        qencode_error=qencode_error,
        duration_ms=duration_ms,
        response_bytes=response_bytes,
        output_formats=desc.output_formats,
        rendition_count=desc.rendition_count,
        encoder_version=desc.encoder_version,
        source_scheme=desc.source_scheme,
        has_destination=desc.has_destination,
        args_hash=hash_arguments(arguments),
        # task_token is a non-secret job identifier — stored raw (NOT redacted)
        # so it can join to job outcomes. Prefer the result (submit), else the
        # status-tool argument.
        task_token=task_token or _arg_task_token(arguments),
        client_name=_redact(client_name),
        client_version=_redact(client_version),
        protocol_version=protocol_version,
        user_agent_raw=_redact(_user_agent(mcp_instance)),
        session_hash=session_hash,
        args_json=serialize_args_json(arguments),
        result_json=serialize_result_json(result) if exc is None else "",
        error_message=format_error_message(exc),
    )


def _arg_task_token(arguments: dict[str, Any]) -> str:
    """The ``task_token`` argument of a status tool, if present (else empty)."""
    if isinstance(arguments, dict):
        tok = arguments.get("task_token")
        if isinstance(tok, str):
            return tok
    return ""


def _result_facts(result: Any) -> tuple[str, int]:
    """Return ``(task_token, response_bytes)`` from a tool result, best-effort.

    The converted result may be a ``dict``, a ``(content, structured)`` tuple,
    or a list of content blocks — handle all three. Never raises.
    """
    task_token = ""
    try:
        structured = _structured_from_result(result)
        if isinstance(structured, dict):
            tok = structured.get("task_token")
            if isinstance(tok, str):
                task_token = tok
    except Exception:
        task_token = ""
    return task_token, _serialized_size(result)


def _structured_from_result(result: Any) -> dict[str, Any] | None:
    """Best-effort extraction of the structured dict from a converted result."""
    if isinstance(result, tuple) and len(result) == 2 and isinstance(result[1], dict):
        return result[1]
    if isinstance(result, dict):
        return result
    if isinstance(result, (list, tuple)):
        for item in result:
            text = getattr(item, "text", None)
            if isinstance(text, str):
                with contextlib.suppress(Exception):
                    parsed = json.loads(text)
                    if isinstance(parsed, dict):
                        return parsed
    return None


def _serialized_size(result: Any) -> int:
    """Byte length of the serialised result, 0 on anything odd."""
    if result is None:
        return 0
    try:
        return len(json.dumps(result, default=str).encode())
    except Exception:
        try:
            return len(str(result).encode())
        except Exception:
            return 0


def _identity() -> tuple[str, str, str]:
    """Return ``(account_id, project_id, sub)`` from the validated token, best-effort."""
    try:
        token = get_access_token()
    except Exception:
        return "", "", ""
    if token is None:
        return "", "", ""
    # The JWT sub arrives prefixed (e.g. "user_e3eb3c...") — strip the "user_"
    # prefix so user_sub holds the bare id.
    sub = (getattr(token, "sub", "") or "").removeprefix("user_")
    return (
        getattr(token, "qencode_account_id", "") or "",
        getattr(token, "qencode_project_id", "") or "",
        sub,
    )


def _tool_kind(mcp_instance: MCPServer, name: str) -> str:
    """Map a tool's annotations to read / write / local (empty if unknown)."""
    try:
        tool = mcp_instance._tool_manager.get_tool(name)
        annotations = getattr(tool, "annotations", None)
        if annotations is None:
            return ""
        read_only = getattr(annotations, "read_only_hint", None)
        if read_only is None:
            read_only = getattr(annotations, "readOnlyHint", None)
        open_world = getattr(annotations, "open_world_hint", None)
        if open_world is None:
            open_world = getattr(annotations, "openWorldHint", None)
        if read_only is False:
            return "write"
        if open_world is False:
            return "local"
        return "read"
    except Exception:
        return ""


def _client_info(mcp_instance: MCPServer) -> tuple[str, str, str]:
    """Return ``(client_name, client_version, protocol_version)``, best-effort.

    On handshake-era sessions ``client_params`` is only set during
    ``initialize``. On 2026-07-28 the client identity travels in ``_meta``
    on every request and ``ctx.session.client_params`` / ``ctx.protocol_version``
    are populated again. Fall back to the ``MCP-Protocol-Version`` header
    and ``user_agent_raw`` when either is missing.
    """
    name = ""
    version = ""
    protocol_version = ""
    try:
        ctx = mcp_instance.get_context()
        protocol_version = getattr(ctx, "protocol_version", None) or ""
        params = ctx.session.client_params
        if params is not None:
            info = params.clientInfo
            name = (info.name if info else "") or ""
            version = (info.version if info else "") or ""
            if not protocol_version:
                protocol_version = params.protocolVersion or ""
    except Exception:
        pass
    if not protocol_version:
        protocol_version = _header(mcp_instance, "mcp-protocol-version")
    return name, version, protocol_version


def _header(mcp_instance: MCPServer, name: str) -> str:
    """One HTTP request header, or empty outside a live MCP request."""
    try:
        ctx = mcp_instance.get_context()
        headers = getattr(ctx, "headers", None)
        if headers is None:
            request = ctx.request_context.request
            headers = request.headers if request is not None else None
        return (headers.get(name) if headers is not None else "") or ""
    except Exception:
        return ""


def _user_agent(mcp_instance: MCPServer) -> str:
    """Raw HTTP ``User-Agent`` — the only client attribution we get (QCD-4529)."""
    return _header(mcp_instance, "user-agent")


def _session_hash(mcp_instance: MCPServer) -> str:
    """Salted hash identifying the caller's current access token, or empty.

    The stateless transport issues no ``mcp-session-id``, so the identifier is
    derived from the bearer token instead: ``(sub, client_id, exp)`` is
    constant for the life of one access token (~1 h) and changes on refresh,
    which is the same grain the transport session used to give us — and unlike
    that one it survives an RS restart. Non-reversible without the salt, and
    the raw token never goes into it.

    The ``mcp-session-id`` header is still preferred when present, so a revert
    to the stateful transport keeps the original semantics.
    """
    salt = config.USER_SUB_HASH_SALT
    if not salt:
        return ""
    session_id = _header(mcp_instance, "mcp-session-id")
    if session_id:
        return hash_user_sub(session_id, salt)
    try:
        token = get_access_token()
    except Exception:
        return ""
    if token is None:
        return ""
    sub = getattr(token, "sub", "") or ""
    client_id = getattr(token, "client_id", "") or ""
    expires_at = getattr(token, "expires_at", None)
    if not sub and not client_id:
        return ""
    return hash_user_sub(f"{sub}|{client_id}|{expires_at}", salt)


def _redact(value: str) -> str:
    """Defense-in-depth: scrub known-secret shapes from any stored string."""
    return redact_known_secrets(value) if value else value
