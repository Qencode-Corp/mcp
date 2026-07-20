#!/usr/bin/env python
"""Run local MCP + fake Qencode upstream for L4 evals.

Terminal 1 (keep running)::

    .venv\\Scripts\\python.exe evals\\serve_fake_stack.py

Then seed a case (terminal 2)::

    curl -X POST http://127.0.0.1:8080/eval/seed -H "Content-Type: application/json" -d @seed.json
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tests._support.env import install_test_env

# Must run before ``import qencode_mcp`` (config reads env at import time).
install_test_env()

from evals._support.eval_auth import configure_shared_eval_as  # noqa: E402

configure_shared_eval_as()

from evals._support.fake_stack import run_fake_stack  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="MCP eval stack (fake Qencode + mock AS/portal)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    run_fake_stack(host=args.host, port=args.port)


if __name__ == "__main__":
    main()
