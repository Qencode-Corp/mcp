"""Denial-of-service hardening primitives (MCP10).

Anchored in ``docs/security/THREAT_MODEL.md`` §2 (T6 — resource-exhaustion
attacker). Two complementary guards live here, because the same threat
appears at two different layers of the stack:

1. **Request-size cap** (``ContentLengthLimitMiddleware``). An ASGI
   middleware that rejects any HTTP request whose declared
   ``Content-Length`` exceeds :data:`MAX_REQUEST_BYTES` with HTTP 413,
   *before* the streamable-HTTP transport buffers the body or hands it
   to the JSON-RPC parser. This stops the cheapest DoS vector — a
   single oversize POST — without needing to inspect any MCP-level
   structure.

2. **Polling cap** (``MAX_POLLS``). A hard ceiling on the number of
   ``status`` round-trips ``wait_for_job`` will perform in one call,
   independent of the caller-supplied ``timeout_seconds``. A malicious
   or buggy client that asks for ``timeout_seconds=1e9`` must not be
   able to pin an event-loop slot indefinitely; the cap converts that
   into a graceful early return with the last observed status.

Both values are deliberately conservative. The largest legitimate MCP
JSON-RPC request we send today is a ``tools/call`` for
``start_encode2_raw`` with a hand-written ABR ladder — measured worst
case is well under 64 KiB. 1 MiB leaves two orders of magnitude of
headroom; tightening it to ~256 KiB would be reasonable in a future
review but is **not** what this layer is for. Likewise, ``MAX_POLLS =
720`` at the default 5 s interval corresponds to one hour of polling
— longer than any legitimate transcoding job we currently surface,
shorter than "forever".

Known limitations (intentional, documented for review):

* **No streaming-body byte counter.** Requests with
  ``Transfer-Encoding: chunked`` and *no* ``Content-Length`` header
  bypass the middleware. MCP streamable-HTTP clients we ship against
  always send ``Content-Length``; if upstream adds a chunked client we
  will need to extend the middleware. This is the cheapest design
  that covers our actual threat surface.
* **No per-IP rate limiting.** That layer belongs at the load-balancer
  / WAF, not the application. We pin only the *per-request* cost.
* **413 body is intentionally tiny** and JSON, so a JSON-RPC client
  sees a parseable error rather than an HTML page.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Receive, Scope, Send

MAX_REQUEST_BYTES: int = 1_048_576
"""Hard ceiling on request body size, in bytes (1 MiB). See module docstring."""

MAX_POLLS: int = 720
"""Hard ceiling on ``wait_for_job`` iterations, regardless of ``timeout_seconds``.

At the default ``poll_interval=5.0`` this is one hour of polling. The
cap is enforced by ``server/tools.py::wait_for_job`` — see that
function for the integration point.
"""

_TOO_LARGE_BODY: bytes = b'{"error":"request body exceeds limit"}'


class ContentLengthLimitMiddleware:
    """Reject HTTP requests whose ``Content-Length`` exceeds ``max_bytes``.

    Decision is taken before the wrapped ASGI app is invoked, so the
    JSON-RPC parser, the OAuth verifier, and the session manager are
    all spared. Non-HTTP scopes (lifespan, websocket) pass through
    untouched.

    The 413 response is a fixed, tiny JSON body so MCP clients parse it
    cleanly rather than getting an HTML error page; the body is also
    short enough to avoid amplification.
    """

    def __init__(self, app: ASGIApp, *, max_bytes: int = MAX_REQUEST_BYTES) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        declared = _declared_content_length(scope)
        if declared is not None and declared > self.max_bytes:
            await _send_413(send)
            await _drain(receive)
            return

        await self.app(scope, receive, send)


def install_dos_limits(mcp_instance: object) -> None:
    """Patch a ``FastMCP`` instance so every ASGI app it produces is wrapped.

    FastMCP builds its Starlette app inside ``streamable_http_app()``
    and exposes no constructor hook for middleware. The cleanest
    surgery is to wrap the method on the instance: production
    ``run()`` and the test fixture ``mcp_asgi_app`` both go through
    it, so a single patch point covers both.

    Idempotent — calling twice does not double-wrap. We mark the
    instance with ``_qencode_dos_installed`` to detect prior
    installation.
    """
    if getattr(mcp_instance, "_qencode_dos_installed", False):
        return

    original = mcp_instance.streamable_http_app  # type: ignore[attr-defined]

    def wrapped():  # noqa: ANN202
        app = original()
        return ContentLengthLimitMiddleware(app, max_bytes=MAX_REQUEST_BYTES)

    mcp_instance.streamable_http_app = wrapped  # type: ignore[attr-defined]
    mcp_instance._qencode_dos_installed = True  # type: ignore[attr-defined]


def _declared_content_length(scope: Scope) -> int | None:
    """Return the integer Content-Length, or ``None`` if missing/malformed.

    A malformed value (non-numeric, negative) is treated as missing
    rather than as "very large": the wrapped ASGI app will see the
    same garbage and decide for itself how to react (usually with a
    400 from the HTTP server's own parser).
    """
    for name, value in scope.get("headers", []) or []:
        if name == b"content-length":
            try:
                size = int(value.decode("latin-1"))
            except (TypeError, ValueError, UnicodeDecodeError):
                return None
            return size if size >= 0 else None
    return None


async def _send_413(send: Send) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(_TOO_LARGE_BODY)).encode("latin-1")),
                (b"connection", b"close"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": _TOO_LARGE_BODY})


async def _drain(receive: Receive) -> None:
    """Consume the request body so the underlying server can close cleanly.

    Without this, some ASGI servers (notably uvicorn under HTTP/1.1
    keep-alive) raise ``ProtocolError`` because we returned before
    reading what the client sent. Drain is bounded by the client's
    own connection — if it's still streaming when we already
    answered 413, the response was already on the wire.
    """
    while True:
        message = await receive()
        if message.get("type") != "http.request":
            return
        if not message.get("more_body", False):
            return
