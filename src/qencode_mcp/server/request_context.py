"""Request-scoped MCP ``Context`` for code that is not a tool parameter.

``mcp`` 2.x removed ``MCPServer.get_context()``. Context is injected into
handlers that declare ``ctx: Context``, but our tools and the usage hook
still need to read the current request from helpers (host gates, analytics).
The usage ``call_tool`` wrapper binds the live ``Context`` here for the
duration of one invocation.
"""

from __future__ import annotations

from contextvars import ContextVar, Token
from typing import Any

_REQUEST_CTX: ContextVar[Any] = ContextVar("qencode_mcp_request_ctx", default=None)


def bind_request_context(ctx: Any) -> Token[Any]:
    """Publish ``ctx`` as the current request context. Pair with ``reset``."""
    return _REQUEST_CTX.set(ctx)


def reset_request_context(token: Token[Any]) -> None:
    _REQUEST_CTX.reset(token)


def get_context() -> Any:
    """Return the ``Context`` bound for this tool call.

    Raises ``LookupError`` outside a live MCP request — the same contract
    ``MCPServer.get_context()`` had in mcp 1.x, so existing try/except
    helpers keep working.
    """
    ctx = _REQUEST_CTX.get()
    if ctx is None:
        raise LookupError("Context is not available outside of a request")
    return ctx
