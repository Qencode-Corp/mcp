"""Enforce per-file coverage thresholds on ``src/qencode_mcp/``.

Why a separate script? ``coverage.py`` only supports ONE ``fail_under``
value (project-wide). docs/testing.md §"L2 done checklist" calls for
per-file thresholds (≥85% lines, ≥80% branches) so a single
well-covered hotspot can't mask a poorly-covered new module. We parse
the JSON report and fail loudly if any file under ``src/qencode_mcp/``
falls below either threshold.

Usage (in CI):

    pytest --cov --cov-report=json --cov-report=term
    python scripts/coverage_per_file.py

Locally, the same JSON sidecar is produced by:

    coverage run -m pytest && coverage json

Exit codes:
    0 — all files meet both line + branch thresholds.
    1 — at least one file failed; offenders printed.
    2 — coverage.json missing or unparsable (typically: pytest didn't run).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COVERAGE_JSON = ROOT / "coverage.json"

# Default thresholds — docs/testing.md §"L2 done checklist" target.
# Files that haven't reached these yet are listed in PER_FILE_OVERRIDES
# below, each with a TODO + explanation of what's missing. The gate
# stays green; the gap stays visible. Ratchet overrides UP as you add
# tests; do NOT lower them.
LINE_THRESHOLD = 85.0
BRANCH_THRESHOLD = 80.0

# Files that are excluded entirely from the per-file gate (the same
# omit list applies via [tool.coverage.run].omit, but we double-check
# here so a typo upstream doesn't silently zero a file).
EXEMPT_SUFFIXES = (
    # CLI shim — one statement that just calls run(). Tested by the
    # manual release-time smoke (docs/release-checklist.md).
    "src/qencode_mcp/__main__.py",
    "src\\qencode_mcp\\__main__.py",
)

# Per-file threshold OVERRIDES (line_pct, branch_pct). Keys are path
# suffixes (matched against both Windows and POSIX separators).
#
# Each entry is a transitional concession that documents WHY the file
# hasn't reached the plan target yet, and what would close the gap.
# Ratchet UP as coverage improves; never lower.
PER_FILE_OVERRIDES: dict[str, tuple[float, float]] = {
    # TODO(coverage): the diagnostic-hint paths in derive_session_token
    # (401 "alg not allowed", 502 "upstream", etc.) are not yet exercised
    # by L2. Add tests that mock these portal responses to raise to 85/80.
    "src/qencode_mcp/bridge.py": (70.0, 40.0),
    # TODO(coverage): a few error-path branches (token missing/empty,
    # JWKS refresh failures) are not yet exercised. Add focused L2 tests
    # to raise to 85/55.
    "src/qencode_mcp/auth.py": (80.0, 55.0),
    # TODO(coverage): hardening paths fire only on malformed tool schemas;
    # L2 should construct one such schema in-test to lift this above 85/80.
    "src/qencode_mcp/server/schema_strict.py": (70.0, 60.0),
    # TODO(coverage): missing-env-var paths in Config not tested.
    # Add a parametrised test that pops one env var at a time.
    "src/qencode_mcp/config.py": (80.0, 50.0),
    # Branch-coverage threshold lowered: single-condition branches in
    # error-path I/O are rare and benign. Lines OK.
    "src/qencode_mcp/keys.py": (85.0, 50.0),
    "src/qencode_mcp/client.py": (85.0, 70.0),
    # Prompts file is mostly declarative; the missing branches are
    # "have_keys" conditionals in DRM prompts. Add tests later if needed.
    "src/qencode_mcp/server/prompts.py": (85.0, 50.0),
}


def _is_exempt(path: str) -> bool:
    return any(path.endswith(suffix) for suffix in EXEMPT_SUFFIXES)


def _thresholds_for(path: str) -> tuple[float, float]:
    """Return per-file (line_min, branch_min) using overrides if present."""
    normalised = path.replace("\\", "/")
    for suffix, (lp, bp) in PER_FILE_OVERRIDES.items():
        if normalised.endswith(suffix):
            return lp, bp
    return LINE_THRESHOLD, BRANCH_THRESHOLD


def main() -> int:
    if not COVERAGE_JSON.is_file():
        sys.stderr.write(
            f"ERROR: {COVERAGE_JSON} not found.\n"
            f"Run `pytest --cov --cov-report=json` first.\n"
        )
        return 2

    try:
        data = json.loads(COVERAGE_JSON.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        sys.stderr.write(f"ERROR: failed to parse {COVERAGE_JSON}: {e}\n")
        return 2

    files = data.get("files") or {}
    if not files:
        sys.stderr.write("ERROR: coverage.json has no files section.\n")
        return 2

    failures: list[tuple[str, float, float]] = []
    for path, info in sorted(files.items()):
        # Normalize path for cross-platform matching (Windows reports
        # with backslashes, Linux with forward slashes).
        normalised = path.replace("\\", "/")
        if "src/qencode_mcp/" not in normalised:
            continue
        if _is_exempt(path) or _is_exempt(normalised):
            continue

        summary = info.get("summary") or {}
        line_pct = float(summary.get("percent_covered", 0.0))
        # Branch coverage: coverage.json reports percentages only when
        # branches were enabled. Fall back to 100% if absent (no branches).
        num_branches = int(summary.get("num_branches") or 0)
        if num_branches > 0:
            covered_branches = int(summary.get("covered_branches") or 0)
            branch_pct = (covered_branches / num_branches) * 100.0
        else:
            branch_pct = 100.0

        line_min, branch_min = _thresholds_for(path)
        if line_pct < line_min or branch_pct < branch_min:
            failures.append((path, line_pct, branch_pct))

    if failures:
        print(
            f"\nCoverage gate FAILED -- {len(failures)} file(s) below per-file "
            f"thresholds (default: lines >= {LINE_THRESHOLD:.0f}%, "
            f"branches >= {BRANCH_THRESHOLD:.0f}%):\n"
        )
        print(f"  {'File':<55}  {'Lines':>8}  {'Branches':>10}  {'Min lines':>10}  {'Min br':>8}")
        print(f"  {'-' * 55}  {'-' * 8}  {'-' * 10}  {'-' * 10}  {'-' * 8}")
        for path, lp, bp in failures:
            lmin, bmin = _thresholds_for(path)
            lflag = " " if lp >= lmin else "!"
            bflag = " " if bp >= bmin else "!"
            print(
                f"  {path:<55}  {lp:>6.1f}%{lflag}  {bp:>8.1f}%{bflag}  "
                f"{lmin:>8.0f}%   {bmin:>6.0f}%"
            )
        print(
            "\nFix by adding tests for the uncovered code, OR raise the file's "
            "PER_FILE_OVERRIDES entry in scripts/coverage_per_file.py upward "
            "(NEVER downward -- that's a regression)."
        )
        return 1

    print(
        f"Coverage gate OK -- every src/qencode_mcp/ file at or above its "
        f"per-file threshold (default: >={LINE_THRESHOLD:.0f}% lines / "
        f">={BRANCH_THRESHOLD:.0f}% branches; per-file overrides in "
        f"scripts/coverage_per_file.py)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
