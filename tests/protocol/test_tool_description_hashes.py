"""L1/L6: pin SHA-256 of each tool description, individually.

Why this exists separately from ``test_schemas_snapshot.py``:

The big snapshot test diffs the WHOLE ``tools/list`` payload — name,
schemas, descriptions, annotations — and the maintainer often updates
it in bulk after a refactor without noticing that a description was
quietly rewritten. The connector's SemVer contract
(README §"Versioning policy") classifies description rewordings as a
PATCH bump, but only if they're intentional. Pinning a SHA-256 per
description in its own JSON file forces every wording change to:

1. Fail this test.
2. Show up as a one-line diff in ``tool_description_hashes.json``.
3. Be discussed in the PR review on its own merits, separately from
   schema/annotation drift in the bulk snapshot.

This is the "schema/test_tool_pinning.py" item from the L5 testing
plan reduced to its essential mechanism — no L5 infrastructure
required, runs as a normal L1 protocol test.

Updating after an intentional description change — paste this
snippet into a Python REPL or save as a one-off script and run it
from the repo root, then copy the printed JSON into the ``hashes``
object of ``tool_description_hashes.json``:

    import hashlib, json
    from pathlib import Path
    snap_path = Path('tests/protocol/tools_list.snapshot.json')
    snap = json.loads(snap_path.read_text(encoding='utf-8'))
    print(json.dumps(
        {t['name']: hashlib.sha256(
            t['description'].encode('utf-8')
        ).hexdigest() for t in snap},
        indent=2,
        sort_keys=True,
    ))

(The snapshot is authoritative for what we've reviewed; you can
also read directly from a running server's ``tools/list`` endpoint.)
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from tests._support.protocol import fetch_tools_list

pytestmark = pytest.mark.protocol

HASHES_FILE = Path(__file__).resolve().parent / "tool_description_hashes.json"


def _expected_hashes() -> dict[str, str]:
    """Load the pinned hashes; underscore keys (``_doc`` etc.) are metadata."""
    payload = json.loads(HASHES_FILE.read_text(encoding="utf-8"))
    hashes = payload.get("hashes")
    assert isinstance(hashes, dict), (
        f"{HASHES_FILE.name} must have a top-level 'hashes' object — found {type(hashes).__name__}"
    )
    return hashes


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@pytest.mark.asyncio
async def test_tool_descriptions_have_explicit_hash(mcp_client) -> None:
    """Every tool's description SHA-256 matches the pinned value.

    Failure modes — what each diff means and how to react:

    * **Missing key** in ``tool_description_hashes.json``: a new tool
      was added without registering its description hash. Add an
      entry. SemVer: MINOR bump (new tool).
    * **Extra key** in ``tool_description_hashes.json``: a tool was
      removed or renamed without trimming the file. Remove the entry.
      SemVer: MAJOR bump (tool removed/renamed).
    * **Hash mismatch**: the wording of a description changed. Decide
      whether the change is intentional. If yes, update the pinned
      hash in the same PR. SemVer: PATCH bump (wording-only) — but
      review the diff carefully, agent behaviour can hinge on prompt
      wording.

    The test does NOT pin schemas / annotations — those are covered by
    ``test_schemas_snapshot.py``. The two tests are designed to fail
    independently so the reviewer sees exactly which category of
    drift they're approving.
    """
    expected = _expected_hashes()
    tools = await fetch_tools_list(mcp_client)

    actual = {t["name"]: _sha256(t.get("description") or "") for t in tools}

    missing = sorted(set(actual) - set(expected))
    extra = sorted(set(expected) - set(actual))
    mismatched: list[tuple[str, str, str]] = sorted(
        (name, expected[name], actual[name])
        for name in (set(actual) & set(expected))
        if expected[name] != actual[name]
    )

    if not (missing or extra or mismatched):
        return

    msgs: list[str] = []
    if missing:
        msgs.append(
            f"Tools without a pinned description hash (add to "
            f"tool_description_hashes.json -> 'hashes'): {missing}"
        )
    if extra:
        msgs.append(
            f"Pinned hashes for tools that no longer exist (remove from "
            f"tool_description_hashes.json -> 'hashes'): {extra}"
        )
    if mismatched:
        lines = "\n  ".join(
            f"- {name}: pinned={pin[:12]}…, actual={act[:12]}… "
            f"(wording changed — bump matters per README versioning policy)"
            for name, pin, act in mismatched
        )
        msgs.append(
            "Tool descriptions changed since last pin. Review each diff and "
            "update the pinned hash IN THE SAME PR (the wording change is the "
            "feature; the hash update is the receipt):\n  " + lines
        )

    pytest.fail("\n\n".join(msgs))
