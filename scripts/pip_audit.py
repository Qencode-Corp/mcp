#!/usr/bin/env python
"""Run pip-audit against the installed environment; fail on any advisory
not listed in scripts/pip-audit-allowlist.txt.

Usage: python scripts/pip_audit.py   (from the venv that has pip-audit installed)
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ALLOWLIST = Path(__file__).with_name("pip-audit-allowlist.txt")


def load_allowlist() -> list[str]:
    ids: list[str] = []
    for raw in ALLOWLIST.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if line:
            ids.append(line)
    return ids


def main() -> int:
    cmd = [sys.executable, "-m", "pip_audit", "--skip-editable"]
    for vuln_id in load_allowlist():
        cmd += ["--ignore-vuln", vuln_id]
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
