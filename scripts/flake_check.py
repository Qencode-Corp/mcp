"""Re-run the L1/L2 suite N times with N distinct shuffled seeds.

Counterpart to ``scripts/flake_stats.py``:
* ``flake_stats.py`` aggregates JUnit XML across past CI runs and reports
  a percentage (used for L3-against-staging stability monitoring).
* ``flake_check.py`` does the same idea for the *local* / *pre-release*
  L1+L2 deterministic suite: rotate the ``pytest-randomly`` seed N times,
  fail if ANY run fails.

docs/testing.md §"L2 done checklist" calls for "no flakes over 50
consecutive shuffled runs" before a release.

Default N=50 matches the plan; locally you can run with N=10 for a
quicker sanity check.

Usage:

    python scripts/flake_check.py                 # 50 runs, NO_NETWORK=1
    python scripts/flake_check.py --runs 10       # quicker local check
    python scripts/flake_check.py --runs 50 --base-seed 12345
    python scripts/flake_check.py --pytest-args="-x tests/unit"

Exit codes:
    0 — every run passed.
    1 — at least one run failed (full failed-seeds list printed).
    2 — invalid invocation.
"""

from __future__ import annotations

import argparse
import shlex
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__.splitlines()[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--runs",
        type=int,
        default=50,
        help="how many shuffled pytest runs to perform (default: 50)",
    )
    parser.add_argument(
        "--base-seed",
        type=int,
        default=None,
        help=(
            "base seed; run i uses base_seed + i. Defaults to int(time.time()) "
            "so successive invocations don't reuse the same seed sequence."
        ),
    )
    parser.add_argument(
        "--pytest-args",
        default="",
        help=(
            "extra args passed verbatim to pytest, e.g. "
            "'--pytest-args=\"-x tests/unit\"'. Default selects the whole suite."
        ),
    )
    parser.add_argument(
        "--keep-going",
        action="store_true",
        help="keep running after the first failure; report all failing seeds at the end",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="suppress per-run pytest output (still shows summary at end)",
    )
    return parser


def _run_one(seed: int, pytest_args: list[str], *, quiet: bool) -> int:
    """Run one pytest invocation with the given seed; return its exit code."""
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "-p",
        "randomly",
        f"--randomly-seed={seed}",
        # --no-header for cleaner aggregated output; -q for short summaries.
        "--no-header",
        "-q",
    ]
    cmd.extend(pytest_args)

    if quiet:
        # Capture and discard stdout; still bubble up the exit code.
        result = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        if result.returncode != 0:
            sys.stderr.write(
                f"\n--- pytest output for failing seed {seed} ---\n"
                f"{result.stdout}\n{result.stderr}\n"
            )
        return result.returncode

    return subprocess.call(cmd, cwd=ROOT)


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.runs < 1:
        sys.stderr.write("ERROR: --runs must be >= 1\n")
        return 2

    base_seed = args.base_seed if args.base_seed is not None else int(time.time())
    pytest_args = shlex.split(args.pytest_args) if args.pytest_args else []

    print(
        f"Flake check: {args.runs} shuffled runs, base seed {base_seed} "
        f"(seeds {base_seed}..{base_seed + args.runs - 1})"
    )
    if pytest_args:
        print(f"Pytest args: {' '.join(pytest_args)}")
    print()

    started = time.monotonic()
    failed_seeds: list[int] = []
    for i in range(args.runs):
        seed = base_seed + i
        run_started = time.monotonic()
        print(f"  Run {i + 1}/{args.runs} (seed={seed}) ... ", end="", flush=True)
        rc = _run_one(seed, pytest_args, quiet=args.quiet)
        elapsed = time.monotonic() - run_started
        if rc == 0:
            print(f"OK ({elapsed:.1f}s)")
        else:
            print(f"FAIL ({elapsed:.1f}s, exit={rc})")
            failed_seeds.append(seed)
            if not args.keep_going:
                break

    total_elapsed = time.monotonic() - started
    print()
    if failed_seeds:
        print(
            f"FLAKE DETECTED -- {len(failed_seeds)} of {args.runs} runs failed "
            f"(total {total_elapsed:.1f}s)."
        )
        print(f"Failed seeds: {failed_seeds}")
        print(
            "\nReproduce locally with:\n"
            f"  pytest -p randomly --randomly-seed={failed_seeds[0]}"
        )
        return 1

    print(
        f"Flake check OK -- {args.runs}/{args.runs} runs passed in "
        f"{total_elapsed:.1f}s."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
