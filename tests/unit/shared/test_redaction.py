"""L2-K: PII / secret redaction across all surfaces (logs + tool responses + exceptions)."""

from __future__ import annotations

import logging
import re

import pytest

from qencode_mcp.errors import QencodeAPIError
from qencode_mcp.server import transcode_video
from tests._support.tool_context import tool_auth_context

pytestmark = pytest.mark.unit

_SECRET = "sk_supersecret_abcdefghij1234567890"
_PRESIGNED = (
    f"https://example.com/v.mp4"
    f"?X-Amz-Signature={_SECRET}&X-Amz-Credential=AKIA_LEAK"
)
_SECRET_PATTERNS = (_SECRET, "AKIA_LEAK", "X-Amz-Signature")


def _assert_no_secret(blob: str, *, label: str) -> None:
    for needle in _SECRET_PATTERNS:
        assert needle not in blob, f"{label}: leaked {needle!r}"


@pytest.mark.asyncio
async def test_qencode_api_error_message_does_not_echo_input_secret(respx_with_fake) -> None:
    """QencodeAPIError surfaced to MCP must not include upstream's echo of caller input."""
    _, fake = respx_with_fake
    # Qencode often echoes back the offending field into ``message`` — the field
    # FastMCP serializes is ``str(exc)``; ``.response`` is raw upstream and not surfaced.
    fake.queue_error("/v1/create_task", error_code=11, message=f"bad source: {_PRESIGNED}")
    async with tool_auth_context(scopes=["transcoding:write"]):
        with pytest.raises(QencodeAPIError) as exc:
            await transcode_video(_PRESIGNED, [{"output": "mp4"}])
    _assert_no_secret(str(exc.value), label="exception.str")
    _assert_no_secret(repr(exc.value), label="exception.repr")


@pytest.mark.asyncio
async def test_logs_do_not_leak_credentials(respx_with_fake, caplog) -> None:
    _, fake = respx_with_fake
    caplog.set_level(logging.DEBUG)
    async with tool_auth_context(scopes=["transcoding:write"]):
        await transcode_video(_PRESIGNED, [{"output": "mp4"}])
    _assert_no_secret(caplog.text, label="caplog")


def test_no_sk_pattern_in_codebase_docstrings() -> None:
    """Smoke: no hard-coded API keys in error messages module."""
    from qencode_mcp import errors

    text = "\n".join(errors.ERROR_MESSAGES.values())
    assert not re.search(r"sk_[A-Za-z0-9]{20,}", text)
