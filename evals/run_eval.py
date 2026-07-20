#!/usr/bin/env python
"""Run one L4 eval case and score the agent trace.

Examples::

    python evals/run_eval.py --list
    python evals/run_eval.py --case ts_001 --dry-run --no-seed
    python evals/run_eval.py --case ts_001 --dry-run --stack-url http://127.0.0.1:8080
    python evals/run_eval.py --case ts_001 --trace path/to/trace.json
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from evals._support.dataset import list_case_ids  # noqa: E402
from evals._support.runner import DEFAULT_STACK_URL, format_summary, run_case  # noqa: E402
from evals._support.trace import EvalTrace  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run one L4 eval case")
    parser.add_argument("--list", action="store_true", help="List dataset case ids")
    parser.add_argument("--case", metavar="ID", help="Case id (e.g. ts_001)")
    parser.add_argument("--dry-run", action="store_true", help="Score ideal trace from expected")
    parser.add_argument(
        "--stack-url",
        default=os.environ.get("EVAL_STACK_URL", DEFAULT_STACK_URL),
        help="Fake stack base URL for POST /eval/seed",
    )
    parser.add_argument("--no-seed", action="store_true", help="Skip POST /eval/seed")
    parser.add_argument("--trace", metavar="PATH", help="JSON trace file to score")
    parser.add_argument("--no-write", action="store_true", help="Do not write evals/results/*.json")
    args = parser.parse_args(argv)

    if args.list:
        for case_id in list_case_ids():
            print(case_id)
        return 0

    if not args.case:
        parser.error("--case ID is required (or use --list)")

    trace = EvalTrace.load(args.trace) if args.trace else None
    if trace is None and not args.dry_run:
        parser.error("provide --trace PATH or use --dry-run")

    try:
        result = run_case(
            args.case,
            trace=trace,
            dry_run=args.dry_run and trace is None,
            stack_url=args.stack_url if not args.no_seed else None,
            seed=not args.no_seed,
            write=not args.no_write,
        )
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(format_summary(result))
    return 0 if result.score.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
