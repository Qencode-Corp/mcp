"""Resolve the Python executable for L4 subprocesses."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def repo_python() -> str:
    """Prefer ``.venv`` so ``serve_fake_stack`` gets dev deps (respx, asgi-lifespan, …)."""
    for candidate in (
        REPO_ROOT / ".venv" / "Scripts" / "python.exe",
        REPO_ROOT / ".venv" / "bin" / "python",
    ):
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def using_repo_venv() -> bool:
    try:
        return Path(repo_python()).resolve() == Path(sys.executable).resolve()
    except OSError:
        return False
