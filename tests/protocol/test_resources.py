"""L1: resources/list + resources/read + error paths.

Phase 1 / docs/testing.md §"L1 — Protocol conformance" requires the
RS to speak the MCP resources methods correctly, independent of the
docs payload semantics (which L2 covers). The four checks here pin:

* ``resources/list`` returns a non-empty array of well-formed entries
  (Phase 1 acceptance criterion "≥1 resource").
* ``resources/read`` returns text contents for both a top-level doc
  URI (``qencode://docs/best-practices``) and a recipe URI
  (``qencode://recipe/hls_abr``) — these are committed-on-disk files
  and the smoke tells us the closure-binding gotcha in
  ``app._register_resources`` (lambda default-arg capture) didn't
  regress to late-binding.
* ``resources/read`` on an unknown URI surfaces as an MCP error, not
  a 500 / silent empty body. Accept either JSON-RPC ``-32602`` style
  or a tool-result-style envelope with content reporting the error —
  FastMCP has shipped both shapes across recent versions.
* ``initialize`` capabilities for resources match what the server
  actually implements (``subscribe: false``, ``listChanged: false``).
  Pinning here AND in ``test_lifecycle.py::EXPECTED_SERVER_CAPABILITIES``
  is deliberate: this file exercises the wire calls that would fail
  if those capabilities were misadvertised; the other file pins the
  ``initialize`` payload itself.
"""

from __future__ import annotations

import pytest

from tests._support.jsonrpc import single_jsonrpc_message
from tests._support.protocol import handshake

pytestmark = [pytest.mark.protocol, pytest.mark.asyncio]


# Two URIs that MUST exist per docs.py loader rules:
# * ``docs/best-practices`` — top-level reference doc loop in ``_build_entries``
# * ``recipe/hls_abr`` — file at src/qencode_mcp/docs/recipes/hls_abr.md
# If either disappears, this test catches it before a release.
_STABLE_DOC_URI = "qencode://docs/best-practices"
_STABLE_RECIPE_URI = "qencode://recipe/hls_abr"


async def _resources_list(mcp_client) -> list[dict]:
    response = await mcp_client.request("resources/list", request_id=11)
    assert response.status_code == 200, response.text
    message = single_jsonrpc_message(response)
    assert "error" not in message, message
    return message["result"]["resources"]


async def _resources_read(mcp_client, uri: str, *, request_id: int = 12) -> dict:
    response = await mcp_client.request(
        "resources/read", {"uri": uri}, request_id=request_id
    )
    assert response.status_code == 200, response.text
    return single_jsonrpc_message(response)


def _is_resource_error(message: dict) -> bool:
    """Unknown-URI failure surface — accept either JSON-RPC error or a
    tool-style result envelope. FastMCP has used both depending on
    the version; we don't pin one to keep this test SDK-version-tolerant.
    """
    if "error" in message:
        return True
    result = message.get("result") or {}
    if result.get("isError") is True:
        return True
    # Some SDK versions return ``contents: []`` for unknown URIs — also acceptable
    # as long as the agent can detect "nothing came back".
    contents = result.get("contents")
    return contents == []


async def test_resources_list_returns_at_least_one_well_formed_entry(mcp_client) -> None:
    """Phase 1 acceptance — ``resources/list`` returns ≥1 resource.

    Every entry has at minimum ``uri`` and ``name``. Most also have
    ``description`` and ``mimeType`` (set by ``app._register_resources``);
    we don't pin those because future SDK changes may rename them.
    """
    await handshake(mcp_client)
    resources = await _resources_list(mcp_client)

    assert resources, "resources/list returned an empty array"
    assert len(resources) >= 1, f"expected ≥1 resource, got {len(resources)}"

    # The two stable URIs MUST be present — they're the ones the prompt
    # templates and the bulk of the docs.py loader rely on.
    uris = {r["uri"] for r in resources}
    assert _STABLE_DOC_URI in uris, (
        f"{_STABLE_DOC_URI} missing from resources/list. Either the "
        f"docs/best-practices.md file was renamed/deleted, or "
        f"_register_resources stopped iterating. Found: {sorted(uris)[:5]}…"
    )
    assert _STABLE_RECIPE_URI in uris, (
        f"{_STABLE_RECIPE_URI} missing — recipes loop in docs.py "
        f"broken. Found {len([u for u in uris if u.startswith('qencode://recipe/')])} "
        f"recipe URIs total."
    )

    # Docs/recipes use the ``qencode://`` scheme; the MCP Apps player widget
    # uses the ``ui://`` scheme (convention for UI resources hosts render in an
    # iframe). Both are legitimate resource schemes on this server.
    for entry in resources:
        assert entry.get("uri", "").startswith(("qencode://", "ui://")), entry
        assert entry.get("name"), f"resource entry missing name: {entry!r}"


async def test_resources_read_returns_text_for_doc_uri(mcp_client) -> None:
    """``resources/read`` on a top-level docs URI returns markdown text."""
    await handshake(mcp_client)
    message = await _resources_read(mcp_client, _STABLE_DOC_URI)
    assert "error" not in message, message
    contents = message["result"]["contents"]
    assert contents and isinstance(contents, list), message["result"]
    first = contents[0]
    assert first.get("uri") == _STABLE_DOC_URI
    # MCP returns either ``text`` (string body) or ``blob`` (base64). Docs
    # are markdown, so ``text`` is the expected shape; assert + smoke for
    # actual H1 in the body.
    assert "text" in first, f"expected text content, got: {first.keys()}"
    body = first["text"]
    assert body.strip(), f"empty text content for {_STABLE_DOC_URI}"
    assert "#" in body, (
        f"{_STABLE_DOC_URI} body has no markdown heading — looks like a wrong file "
        f"was served, or _register_resources read() returned the wrong path."
    )


async def test_resources_read_returns_text_for_recipe_uri(mcp_client) -> None:
    """``resources/read`` on a recipe URI returns markdown text — separate
    from the docs URI test so that a regression in EITHER the docs loop
    OR the recipes loop in ``docs.py::_build_entries`` is unambiguous.
    """
    await handshake(mcp_client)
    message = await _resources_read(mcp_client, _STABLE_RECIPE_URI)
    assert "error" not in message, message
    contents = message["result"]["contents"]
    first = contents[0]
    body = first.get("text", "")
    assert body.strip(), f"empty body for {_STABLE_RECIPE_URI}"
    # Recipe markdown bodies all mention ``output``-shape examples — weak
    # smoke but catches "served wrong file" regressions.
    assert "output" in body.lower(), (
        f"{_STABLE_RECIPE_URI} body has no 'output' mention — wrong file served?"
    )


async def test_resources_read_unknown_uri_surfaces_error(mcp_client) -> None:
    """Unknown URI MUST NOT return success with bogus content.

    Accept either JSON-RPC error envelope (``-32602``-style) or the
    tool-result-style ``isError: true`` / ``contents: []`` envelope —
    FastMCP has shipped both, and which one fires is not part of the
    MCP wire contract we want to pin here. The contract IS: the
    agent must be able to detect "this URI is unknown".
    """
    await handshake(mcp_client)
    message = await _resources_read(
        mcp_client, "qencode://recipe/does-not-exist-xyz", request_id=13
    )
    assert _is_resource_error(message), (
        f"unknown URI returned a success-looking envelope without error or "
        f"isError marker; agent has no way to detect the failure. message={message!r}"
    )


async def test_initialize_capabilities_match_resources_subscribe_false(mcp_client) -> None:
    """Pinning ``resources.subscribe: false`` AND ``listChanged: false`` so
    the wire reality stays in sync with what we declare.

    Why both files (this + ``test_lifecycle.py``) pin capabilities:
    that file pins the ``initialize`` payload; this one is the receipt
    that the actual ``resources/...`` methods exhibit the declared
    behaviour. If we ever flip ``subscribe`` to ``true``, both files
    fail in tandem and we get a forcing function to also wire up
    ``resources/subscribe``.
    """
    result = await mcp_client.initialize()
    resources_caps = result["capabilities"].get("resources") or {}
    assert resources_caps.get("subscribe") is False, (
        f"resources.subscribe must be false (we don't implement subscriptions). "
        f"capabilities.resources={resources_caps!r}"
    )
    assert resources_caps.get("listChanged") is False, (
        f"resources.listChanged must be false (no dynamic resource set). "
        f"capabilities.resources={resources_caps!r}"
    )
