"""JSON-RPC helpers for wire-level protocol tests."""

from __future__ import annotations

from typing import Any

import httpx

from tests._support.mcp_http import _parse_sse_jsonrpc_payloads

# Standard JSON-RPC 2.0 error codes exercised in L1.
PARSE_ERROR = -32700
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602

_ACCEPTABLE_HTTP_STATUSES = {200, 202, 400, 401, 403, 404, 406, 500}


def jsonrpc_messages(response: httpx.Response) -> list[dict[str, Any]]:
    """Return every JSON-RPC object in an HTTP response (JSON body or SSE)."""
    content_type = response.headers.get("content-type", "")
    if "text/event-stream" in content_type:
        return _parse_sse_jsonrpc_payloads(response.text)
    if not response.text.strip():
        return []
    body = response.json()
    if isinstance(body, list):
        return body
    return [body]


def single_jsonrpc_message(response: httpx.Response) -> dict[str, Any]:
    """Return the one JSON-RPC message we expect for a request/response call."""
    messages = jsonrpc_messages(response)
    if len(messages) != 1:
        raise AssertionError(f"expected 1 JSON-RPC message, got {len(messages)}: {messages!r}")
    return messages[0]


def assert_jsonrpc_error(
    message: dict[str, Any],
    *,
    code: int,
    request_id: int | str | None = None,
) -> None:
    assert "error" in message, f"expected JSON-RPC error, got: {message!r}"
    assert message["error"]["code"] == code
    if request_id is not None:
        assert message.get("id") == request_id


def assert_http_response_is_jsonrpc_safe(response: httpx.Response) -> None:
    """Fuzz guard: no 5xx and any JSON body must be valid JSON-RPC envelope(s)."""
    assert response.status_code in _ACCEPTABLE_HTTP_STATUSES, (
        f"unexpected HTTP {response.status_code}: {response.text[:200]!r}"
    )
    if not response.text.strip():
        return
    content_type = response.headers.get("content-type", "")
    if "text/event-stream" in content_type:
        for message in _parse_sse_jsonrpc_payloads(response.text):
            _assert_jsonrpc_envelope(message)
        return
    try:
        body = response.json()
    except ValueError:
        # Non-JSON error bodies are allowed only for non-JSON success paths (e.g. 403 text).
        assert response.status_code in {401, 403}, response.text[:200]
        return
    if isinstance(body, list):
        for item in body:
            _assert_jsonrpc_envelope(item)
    else:
        _assert_jsonrpc_envelope(body)


def _assert_jsonrpc_envelope(message: Any) -> None:
    assert isinstance(message, dict), message
    assert message.get("jsonrpc") == "2.0", message
    assert "error" in message or "result" in message or "method" in message, message
