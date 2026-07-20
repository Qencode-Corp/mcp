"""Committed schema assets must be UTF-8 — Linux deploy reads them as such."""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_DOCS_DIR = Path(__file__).resolve().parents[2] / "src" / "qencode_mcp" / "docs"


@pytest.mark.parametrize("name", ["schema-digest.md", "schema-index.json"])
def test_schema_asset_is_valid_utf8(name: str) -> None:
    (_DOCS_DIR / name).read_bytes().decode("utf-8")
