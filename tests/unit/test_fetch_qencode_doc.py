"""L2: fetch_qencode_doc — local docs only (TZ A) + B-category URI validation.

docs/testing.md §"Test categories" — Category B (Input validation):
``fetch_qencode_doc`` accepts any string and looks it up in
``docs_module.RESOURCES``. Misses surface as ``{"error": "Unknown URI…",
"available_uris": [...]}`` — never a Python exception, never a path
traversal. We pin that:

* Unknown URI in the correct namespace → error dict, content suppressed.
* URI outside the ``qencode://`` namespace → treated as unknown (NOT a
  surprise path-walk into ``http://...``).
* URI with ``..`` segments → treated as unknown (NOT a directory escape).
* The error reply always lists ``available_uris`` so the agent can self-correct.

This catches the OWASP-MCP-style "directory traversal via resource URI"
class of bug before it ships.
"""

from __future__ import annotations

import pytest

from qencode_mcp.server import fetch_qencode_doc
from tests._support.tool_context import tool_auth_context

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_returns_doc_content(respx_with_fake) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:read"]):
        result = await fetch_qencode_doc("qencode://docs/best-practices")
    assert result["uri"] == "qencode://docs/best-practices"
    assert result["content"]
    assert fake.calls == []


@pytest.mark.asyncio
async def test_returns_recipe_content(respx_with_fake) -> None:
    """Separate test for the recipe loop so a docs/recipes regression
    is unambiguous (mirrors split in ``tests/protocol/test_resources.py``).
    """
    _, _fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:read"]):
        result = await fetch_qencode_doc("qencode://recipe/hls_abr")
    assert result["uri"] == "qencode://recipe/hls_abr"
    assert result["mime_type"] == "text/markdown"
    assert "output" in result["content"].lower()


# ---------------------------------------------------------------------------
# Category B — input validation: unknown / out-of-namespace / traversal
# ---------------------------------------------------------------------------


# (label, uri) — every one of these must surface as a structured error,
# NEVER as a file read, NEVER as a Python exception.
_BAD_URIS = [
    pytest.param("qencode://recipe/does_not_exist", id="unknown_in_namespace"),
    pytest.param("qencode://docs/missing", id="unknown_doc"),
    pytest.param("qencode://schema/missing", id="unknown_schema"),
    pytest.param("http://evil.example.com/x", id="outside_namespace_http"),
    pytest.param("file:///etc/passwd", id="outside_namespace_file"),
    pytest.param("ftp://malicious/x", id="outside_namespace_ftp"),
    pytest.param("/etc/passwd", id="bare_filesystem_path"),
    # Path traversal — must NOT escape the docs/ directory under any URI shape.
    # The lookup is dict-based, so traversal is impossible by construction;
    # this test pins that there isn't a future "normalize URI then read file"
    # regression that opens the door.
    pytest.param("qencode://recipe/../../../../etc/passwd", id="traversal_dotdot"),
    pytest.param("qencode://docs/../recipes/hls_abr", id="traversal_inside_ns"),
    pytest.param("", id="empty_uri"),
    pytest.param("   ", id="whitespace_uri"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("uri", _BAD_URIS)
async def test_bad_uri_returns_error_dict_with_alternatives(
    respx_with_fake, uri: str
) -> None:
    """Every bad URI surfaces the same structured error envelope:
    ``{"error": "Unknown URI: …", "available_uris": [...]}``.

    Two things this guarantees:
    * No path-traversal: the lookup is a dict miss, NOT a file read.
    * Self-correcting agent UX: ``available_uris`` enumerates the legal
      URIs so the agent can pick one and retry without a clarifying
      round-trip.
    """
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:read"]):
        result = await fetch_qencode_doc(uri)

    assert "error" in result, (
        f"bad URI {uri!r} returned a success envelope — POSSIBLE PATH "
        f"TRAVERSAL or normalisation bug. Result: {result!r}"
    )
    assert "content" not in result, (
        f"error envelope leaked content for {uri!r}: {result!r}"
    )
    assert isinstance(result.get("available_uris"), list) and result["available_uris"], (
        f"error envelope for {uri!r} missing available_uris helper"
    )
    # Sanity: every advertised available URI is in the correct namespace.
    for advertised in result["available_uris"]:
        assert advertised.startswith("qencode://"), (
            f"available_uris contains non-qencode URI: {advertised!r}"
        )
    # Hard guarantee: NEVER hit the network for this tool.
    assert fake.calls == [], "fetch_qencode_doc must not hit the API"
