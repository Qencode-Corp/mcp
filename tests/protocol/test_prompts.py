"""L1: prompts/list + prompts/get + error paths + snapshot.

Phase 1 / docs/testing.md §"L1 — Protocol conformance" calls out
``prompts/list`` and ``prompts/get`` for ALL declared templates as
the must-have prompt coverage. Mirrors the structure of
``test_resources.py`` and ``test_schemas_snapshot.py``.

Four checks:

1. ``prompts/list`` returns ≥1 entry; every entry has a non-empty
   description and a well-formed ``arguments`` array.
2. ``prompts/get`` for EVERY prompt, with placeholder values for all
   declared required arguments, returns a ``messages`` array of the
   right shape (role ∈ {user, assistant}; content has ``type`` and
   ``text``). One test per prompt via parametrize so a failure points
   at the offender, not "some prompt".
3. ``prompts/get`` with a missing required argument surfaces an MCP
   error (JSON-RPC -32602 style or ``isError`` envelope — accept either
   to match the same FastMCP-version-tolerance pattern as
   ``test_resources.py``).
4. ``prompts/list`` matches ``prompts_list.snapshot.json`` byte-for-byte
   (after normalisation). Updating a prompt's name / description / args
   requires regenerating the snapshot in the same PR (the same review
   discipline as ``tools_list.snapshot.json``).

To regenerate the snapshot after an intentional change:

    # Boot a server in process, list prompts, normalise, write to disk.
    # See README §"Updating prompt snapshots" if added; otherwise the
    # one-off script lives next to tools_list.snapshot.json regen notes.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tests._support.jsonrpc import single_jsonrpc_message
from tests._support.protocol import handshake

pytestmark = [pytest.mark.protocol, pytest.mark.asyncio]

SNAPSHOT_PATH = Path(__file__).resolve().parent / "prompts_list.snapshot.json"


def _normalize_prompts(prompts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Stable projection for snapshot comparison.

    Mirrors ``normalize_tools_for_snapshot`` in spirit: sort by name,
    keep only the fields we want to pin (name, description, arguments).
    Argument order is preserved as the server returned it (FastMCP
    sorts by parameter declaration order, not alphabetically — this
    is the agent-observable order).
    """
    out: list[dict[str, Any]] = []
    for p in sorted(prompts, key=lambda p: p["name"]):
        out.append(
            {
                "name": p["name"],
                "description": p.get("description"),
                "arguments": p.get("arguments") or [],
            }
        )
    return out


def _load_snapshot() -> list[dict[str, Any]]:
    return json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))


async def _prompts_list(mcp_client) -> list[dict[str, Any]]:
    response = await mcp_client.request("prompts/list", request_id=21)
    assert response.status_code == 200, response.text
    message = single_jsonrpc_message(response)
    assert "error" not in message, message
    return message["result"]["prompts"]


async def _prompts_get(
    mcp_client,
    name: str,
    arguments: dict[str, Any] | None,
    *,
    request_id: int = 22,
) -> dict[str, Any]:
    params: dict[str, Any] = {"name": name}
    if arguments is not None:
        params["arguments"] = arguments
    response = await mcp_client.request("prompts/get", params, request_id=request_id)
    assert response.status_code == 200, response.text
    return single_jsonrpc_message(response)


def _is_invalid_params(message: dict[str, Any]) -> bool:
    """FastMCP serves "missing required arg" as either a JSON-RPC error
    (typically -32602) or as an ``isError: true`` result envelope. Accept
    either — same SDK-version-tolerance as ``test_resources.py``.
    """
    if "error" in message:
        return True
    result = message.get("result") or {}
    return result.get("isError") is True


def _placeholder_for(arg_name: str) -> str:
    """Argument values used to fill required slots — opaque placeholders.

    Returning a recognisable marker (``__test_<name>__``) is more useful
    than a bare empty string: if the prompt body ever shows up in test
    output, the marker pinpoints which arg leaked.
    """
    return f"__test_{arg_name}__"


def _minimal_required_args(prompt: dict[str, Any]) -> dict[str, str]:
    """Build a kwargs dict with placeholders for every required argument."""
    return {
        arg["name"]: _placeholder_for(arg["name"])
        for arg in (prompt.get("arguments") or [])
        if arg.get("required")
    }


# ---------------------------------------------------------------------------
# 1) list
# ---------------------------------------------------------------------------


async def test_prompts_list_returns_at_least_one_entry_with_description(mcp_client) -> None:
    """``prompts/list`` returns ≥1 prompt; every entry has a non-empty
    description. Catching empty descriptions early — agent UIs render
    them in slash-command menus, an empty one looks like a bug.
    """
    await handshake(mcp_client)
    prompts = await _prompts_list(mcp_client)

    assert prompts, "prompts/list returned an empty array"
    assert len(prompts) >= 1

    bad_descriptions = [
        p["name"] for p in prompts if not (p.get("description") or "").strip()
    ]
    assert not bad_descriptions, (
        f"prompt(s) without a description (slash-command UI will show a blank "
        f"line): {bad_descriptions}"
    )

    for prompt in prompts:
        args = prompt.get("arguments")
        # FastMCP serialises a no-arg prompt as ``arguments: []`` or missing —
        # both fine. When present, every entry must have a name + ``required``.
        if args is not None:
            for arg in args:
                assert isinstance(arg, dict) and arg.get("name"), arg
                assert isinstance(arg.get("required"), bool), arg


# ---------------------------------------------------------------------------
# 2) get — one parametrize per declared prompt
# ---------------------------------------------------------------------------


def _all_prompt_names() -> list[str]:
    """Names from the snapshot — the file is the source of truth for
    parametrize IDs. If a prompt is added/removed, regenerate the
    snapshot first; the parametrize list updates automatically.
    """
    return [p["name"] for p in _load_snapshot()]


@pytest.mark.parametrize("prompt_name", _all_prompt_names())
async def test_prompts_get_returns_well_formed_messages(
    mcp_client, prompt_name: str
) -> None:
    """``prompts/get`` for one specific prompt, filling required args
    with placeholders, returns a non-empty ``messages`` array of the
    right shape. One test per prompt so a single broken prompt produces
    one failing test, not a buried assertion deep in a loop.
    """
    await handshake(mcp_client)
    prompts = await _prompts_list(mcp_client)
    by_name = {p["name"]: p for p in prompts}
    prompt = by_name.get(prompt_name)
    assert prompt is not None, (
        f"snapshot lists prompt {prompt_name!r} but server didn't return it — "
        f"snapshot stale, regenerate prompts_list.snapshot.json."
    )

    args = _minimal_required_args(prompt)
    message = await _prompts_get(mcp_client, prompt_name, args)
    assert "error" not in message, (
        f"prompts/get({prompt_name!r}) with minimal required args returned "
        f"a JSON-RPC error: {message['error']!r}. Args sent: {args!r}."
    )
    result = message["result"]
    messages = result.get("messages")
    assert isinstance(messages, list) and messages, (
        f"prompts/get({prompt_name!r}) returned no messages: {result!r}"
    )

    for m in messages:
        assert m.get("role") in {"user", "assistant"}, m
        content = m.get("content")
        assert isinstance(content, dict), m
        assert content.get("type") == "text", content
        text = content.get("text", "")
        assert isinstance(text, str) and text.strip(), (
            f"prompts/get({prompt_name!r}) emitted an empty-text message: {m!r}"
        )


# ---------------------------------------------------------------------------
# 3) error — missing required argument
# ---------------------------------------------------------------------------


def _prompt_with_required_arg() -> str:
    """Pick any prompt that has at least one required argument. Most do.

    The first hit in the snapshot keeps the test deterministic — sorted
    by name means this is stable across runs.
    """
    for p in _load_snapshot():
        for arg in p.get("arguments") or []:
            if arg.get("required"):
                return p["name"]
    pytest.skip("no prompt declares a required argument; nothing to assert here")


async def test_prompts_get_with_missing_required_argument_errors(mcp_client) -> None:
    """A prompts/get call missing a required argument must NOT silently
    succeed with an empty / half-rendered template — that would mislead
    the agent. Surface MUST be an MCP error (any flavour).
    """
    name = _prompt_with_required_arg()
    await handshake(mcp_client)
    message = await _prompts_get(mcp_client, name, {}, request_id=33)
    assert _is_invalid_params(message), (
        f"prompts/get({name!r}) with no arguments returned a success-looking "
        f"envelope. Server is filling required args with defaults / empties "
        f"instead of refusing — agent has no way to know its input was "
        f"incomplete. message={message!r}"
    )


# ---------------------------------------------------------------------------
# 4) snapshot
# ---------------------------------------------------------------------------


async def test_prompts_list_matches_snapshot(mcp_client) -> None:
    """``prompts/list`` matches ``prompts_list.snapshot.json``.

    Failure modes:
    * New prompt registered — add to snapshot.
    * Prompt removed/renamed — remove from snapshot (this is the
      MAJOR-bump signal per README §"Versioning policy").
    * Argument added/removed / required flag flipped — update snapshot
      (MAJOR if required flipped to true on existing prompt; MINOR
      otherwise).
    * Description rewording — update snapshot (PATCH bump).

    To regenerate (run from repo root, with NO_NETWORK=1):

        # See test_tool_description_hashes.py docstring for the equivalent
        # snippet pattern. The prompts version boots an in-process server
        # and dumps the normalised prompts/list output.
    """
    await handshake(mcp_client)
    actual = _normalize_prompts(await _prompts_list(mcp_client))
    expected = _load_snapshot()
    assert actual == expected, (
        f"prompts/list drifted from snapshot. Review and update "
        f"{SNAPSHOT_PATH.name} if the change is intentional (and bump "
        f"the connector version per README §'Versioning policy' if the "
        f"change is breaking)."
    )
