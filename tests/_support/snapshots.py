"""Normalize MCP discovery payloads for golden-file comparison."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def normalize_tools_for_snapshot(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Stable, sorted projection of tools/list for L6 review."""
    out: list[dict[str, Any]] = []
    for tool in sorted(tools, key=lambda t: t["name"]):
        out.append(
            {
                "name": tool["name"],
                "description": tool.get("description"),
                "inputSchema": tool.get("inputSchema"),
                "outputSchema": tool.get("outputSchema"),
                "annotations": tool.get("annotations"),
            }
        )
    return out


def load_tools_snapshot(path: Path) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))


def dump_tools_snapshot(path: Path, tools: list[dict[str, Any]]) -> None:
    path.write_text(
        json.dumps(normalize_tools_for_snapshot(tools), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
