"""Assert MCP ``tools/call`` result shape on the wire."""

from __future__ import annotations

from typing import Any


def assert_tool_execution_error(
    message: dict[str, Any],
    *,
    text_contains: str | None = None,
) -> None:
    """Tool-level failure: ``isError: true`` in ``result``, not a JSON-RPC error."""
    assert "error" not in message, f"expected tools/call result, got error: {message!r}"
    assert "result" in message, message
    result = message["result"]
    assert result.get("isError") is True, result
    assert_tool_content_array(result)
    if text_contains is not None:
        texts = [b.get("text", "") for b in result["content"] if b.get("type") == "text"]
        assert text_contains in "\n".join(texts), texts


def assert_tool_content_array(result: dict[str, Any]) -> None:
    content = result.get("content")
    assert isinstance(content, list) and content, result
    for block in content:
        assert isinstance(block, dict) and block.get("type"), block
