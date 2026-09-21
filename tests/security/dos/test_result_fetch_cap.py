"""L5 / MCP10: ``fetch_job_result`` cannot be made to read an unbounded body.

The tool GETs a URL the *agent* supplies. A result file is normally tiny (the
QCD-4560 repro was 1299 bytes), but nothing stops an attacker-influenced
status — or an honest mistake — from pointing it at a multi-gigabyte object
served with a text content-type. Without a cap the RS would buffer all of it
in memory and hand it to the model.

``tests/unit/test_fetch_job_result.py`` proves the streaming loop truncates at
an *injected* ``max_bytes``. This file pins the two things that file cannot:

1. the DEFAULT cap is the one actually applied on the tool path (no argument
   is threaded through, so a refactor could silently drop it), and
2. the constant itself does not drift upwards unnoticed.
"""

from __future__ import annotations

import httpx
import pytest
import respx

from qencode_mcp.results import MAX_RESULT_BYTES
from qencode_mcp.server import fetch_job_result
from tests._support.tool_context import tool_auth_context

pytestmark = pytest.mark.security

_URL = "https://storage-nyc3.qencode.com/abc123/speech_to_text/1-0/transcript.txt"


def test_max_result_bytes_is_a_reasonable_default() -> None:
    """Drift guard: raising the cap is a deliberate memory-budget decision."""
    assert MAX_RESULT_BYTES == 5 * 1024 * 1024, (
        f"MAX_RESULT_BYTES drifted to {MAX_RESULT_BYTES} — if you intend to "
        f"change the per-file read budget, update this test and say why in the "
        f"commit message."
    )


@pytest.mark.asyncio
async def test_oversize_result_file_is_capped_on_the_tool_path() -> None:
    """A body past the default cap comes back truncated, not whole.

    ``size_bytes == MAX_RESULT_BYTES`` is the load-bearing assertion: it proves
    the tool stopped reading at the cap instead of buffering the full body and
    merely flagging it afterwards.
    """
    oversize = "A" * (MAX_RESULT_BYTES + 4096)
    with respx.mock(assert_all_called=False) as router:
        router.get(_URL).mock(
            return_value=httpx.Response(
                200, text=oversize, headers={"content-type": "text/plain"}
            )
        )
        async with tool_auth_context():
            result = await fetch_job_result(_URL)

    assert result["truncated"] is True
    assert result["size_bytes"] == MAX_RESULT_BYTES
    # A truncated body would not parse — the tool must not offer a half object.
    assert "result_json" not in result
