"""Load and compare MCP tool annotations against the human-reviewed expected file."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

# Keys hosts rely on for permission gating (MCP tool annotations spec).
_ANNOTATION_KEYS = (
    "readOnlyHint",
    "destructiveHint",
    "idempotentHint",
    "openWorldHint",
)

EXPECTED_PATH = Path(__file__).resolve().parent.parent / "protocol" / "annotations.expected.json"


def load_expected_annotations() -> dict[str, dict[str, bool]]:
    """Return tool name → expected annotation hints (reviewed on every tool change)."""
    data = json.loads(EXPECTED_PATH.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError(f"{EXPECTED_PATH} must be a JSON object")
    return data


def normalize_annotations(raw: Any) -> dict[str, bool]:
    """Extract the four standard hints from a tools/list annotation object."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise TypeError(f"annotations must be a dict, got {type(raw).__name__}")
    return {key: bool(raw[key]) for key in _ANNOTATION_KEYS if key in raw and raw[key] is not None}


def assert_tools_match_expected(tools: list[dict[str, Any]]) -> None:
    """Assert every listed tool's annotations match ``annotations.expected.json``."""
    expected = load_expected_annotations()
    by_name = {tool["name"]: tool for tool in tools}

    missing = sorted(set(expected) - set(by_name))
    if missing:
        raise AssertionError(f"tools/list missing expected tools: {missing}")

    extra = sorted(set(by_name) - set(expected))
    if extra:
        raise AssertionError(
            f"tools/list has tools not in annotations.expected.json (add reviewed entries): {extra}"
        )

    errors: list[str] = []
    for name, want in expected.items():
        got = normalize_annotations(by_name[name].get("annotations"))
        if got != want:
            errors.append(f"{name}: expected {want}, got {got or None}")

    if errors:
        raise AssertionError(
            "Tool annotations mismatch (security-critical; update tools.py and/or "
            "annotations.expected.json after human review):\n  - "
            + "\n  - ".join(errors)
        )
