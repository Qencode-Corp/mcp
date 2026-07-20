"""L6: tools/list discovery snapshot (human-reviewed)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests._support.protocol import fetch_tools_list
from tests._support.snapshots import load_tools_snapshot, normalize_tools_for_snapshot

pytestmark = pytest.mark.protocol

SNAPSHOT = Path(__file__).resolve().parent / "tools_list.snapshot.json"


@pytest.mark.asyncio
async def test_tools_list_matches_snapshot(mcp_client) -> None:
    actual = normalize_tools_for_snapshot(await fetch_tools_list(mcp_client))
    expected = load_tools_snapshot(SNAPSHOT)
    assert actual == expected, f"Review and update {SNAPSHOT.name} if intentional."
