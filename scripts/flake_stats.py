#!/usr/bin/env python3
"""Aggregate per-test flake rate across N JUnit XML runs.

Phase 2 §"L3 done checklist — Flake rate <1%" requires evidence that
the L3 suite is reproducibly stable. This script is the evidence:
given a directory of JUnit XML files (one per pytest run), it prints
per-test pass/fail counts and an overall fail percentage. Anything
above 1% means the suite is too noisy for a release gate.

Two input modes:

    # 1. Local mode: read XMLs from a directory.
    #    Produced by `python scripts/integration.py <profile> <target> --repeat N`.
    python scripts/flake_stats.py --local flake-runs/all

    # 2. CI mode: pull JUnit XML artefacts from the last N successful
    #    `integration.yml` runs on `main` via the gh CLI, then aggregate.
    python scripts/flake_stats.py --gh --last 10

The CI mode is best-effort — it relies on `actions/upload-artifact`
naming and `gh run download` semantics; if either changes upstream
the script prints a clear "no XMLs found" rather than crashing.

Designed to be read once a release: the output is a single human
table, not JSON. If you want machine-readable output, pipe to a
parser yourself (`--print-csv`).
"""

from __future__ import annotations

import argparse
import csv
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

# Force UTF-8 stdout on narrower Windows codepages, same as integration.py.
try:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    sys.stderr.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
except Exception:
    pass


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------


@dataclass
class TestStats:
    """Per-test outcome counts across N runs."""

    nodeid: str
    runs: int = 0
    passed: int = 0
    failed: int = 0
    errored: int = 0
    skipped: int = 0
    failure_runs: list[str] = field(default_factory=list)

    @property
    def fail_rate(self) -> float:
        """Failed + errored / total runs that actually executed (excludes skips)."""
        executed = self.runs - self.skipped
        if executed <= 0:
            return 0.0
        return (self.failed + self.errored) / executed


def _classify(case: ET.Element) -> str:
    """Map a JUnit ``<testcase>`` element to one of pass/fail/error/skip.

    JUnit's vocabulary: a child ``<failure>`` is an assertion failure,
    ``<error>`` is an uncaught exception (incl. collection errors),
    ``<skipped>`` is a skip/xfail. Nothing = pass.
    """
    for tag in ("failure", "error", "skipped"):
        if case.find(tag) is not None:
            return {"failure": "failed", "error": "errored", "skipped": "skipped"}[tag]
    return "passed"


def _ingest_xml(path: Path, stats: dict[str, TestStats]) -> int:
    """Read one JUnit XML and update the running ``stats`` dict in place.

    Returns the number of testcases ingested from this file.
    """
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as e:
        print(f"warn: {path} is not valid XML ({e}); skipping", file=sys.stderr)
        return 0

    # JUnit XMLs are either <testsuite>...</testsuite> or
    # <testsuites><testsuite>...</testsuites>. Handle both.
    suites = root.findall(".//testsuite") if root.tag == "testsuites" else [root]
    ingested = 0
    for suite in suites:
        for case in suite.findall("testcase"):
            classname = case.attrib.get("classname", "")
            name = case.attrib.get("name", "")
            nodeid = f"{classname}::{name}" if classname else name
            outcome = _classify(case)
            stat = stats.setdefault(nodeid, TestStats(nodeid=nodeid))
            stat.runs += 1
            setattr(stat, outcome, getattr(stat, outcome) + 1)
            if outcome in ("failed", "errored"):
                stat.failure_runs.append(path.stem)
            ingested += 1
    return ingested


def aggregate(xml_paths: list[Path]) -> dict[str, TestStats]:
    """Aggregate per-test counts across ``xml_paths``."""
    stats: dict[str, TestStats] = {}
    for p in sorted(xml_paths):
        n = _ingest_xml(p, stats)
        print(f"  ingested {p.name}: {n} testcases", file=sys.stderr)
    return stats


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------


def _suite_totals(stats: dict[str, TestStats]) -> tuple[int, int, int, int, int]:
    total = passed = failed = errored = skipped = 0
    for s in stats.values():
        total += s.runs
        passed += s.passed
        failed += s.failed
        errored += s.errored
        skipped += s.skipped
    return total, passed, failed, errored, skipped


def print_report(stats: dict[str, TestStats], runs: int) -> int:
    """Print a human-readable flake report. Returns non-zero if rate > 1%.

    The 1% threshold is the Phase 2 done-checklist value. Returning a
    non-zero exit code lets CI gate releases on a `flake_stats.py`
    invocation in a follow-up workflow.
    """
    if not stats:
        print("no testcases ingested — pass --local DIR or --gh", file=sys.stderr)
        return 2

    total, passed, failed, errored, skipped = _suite_totals(stats)
    executed = total - skipped
    overall_rate = 0.0 if executed <= 0 else (failed + errored) / executed * 100

    flaky = [s for s in stats.values() if s.failed + s.errored > 0]
    flaky.sort(key=lambda s: (-s.fail_rate, -s.failed - s.errored, s.nodeid))

    print()
    print(f"=== L3 flake report ({runs} run(s), {len(stats)} unique tests) ===")
    print(
        f"   total executions: {total}    "
        f"passed: {passed}  failed: {failed}  errored: {errored}  skipped: {skipped}"
    )
    print(
        f"   overall fail rate (failed+errored / executed): {overall_rate:.2f}%   "
        f"target: <1%   "
        f"{'OK' if overall_rate < 1.0 else 'OVER BUDGET'}"
    )

    if not flaky:
        print()
        print("   no flaky tests — every run was green")
        return 0 if overall_rate < 1.0 else 1

    print()
    print(f"   flaky tests ({len(flaky)}):")
    print(f"     {'fail_rate':>10}  {'fail/exec':>10}  test")
    print(f"     {'-' * 10}  {'-' * 10}  {'-' * 60}")
    for s in flaky:
        rate_pct = s.fail_rate * 100
        executed_per_test = s.runs - s.skipped
        print(
            f"     {rate_pct:>9.1f}%  "
            f"{s.failed + s.errored:>4}/{executed_per_test:<5}  "
            f"{s.nodeid}"
        )
        # Show which run(s) tipped the test over.
        if s.failure_runs:
            joined = ", ".join(s.failure_runs[:5])
            tail = "" if len(s.failure_runs) <= 5 else f", +{len(s.failure_runs) - 5} more"
            print(f"                              failed in: {joined}{tail}")

    return 0 if overall_rate < 1.0 else 1


def write_csv(stats: dict[str, TestStats], path: Path) -> None:
    """Dump per-test stats as CSV for downstream tooling (spreadsheet, BI)."""
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["nodeid", "runs", "passed", "failed", "errored", "skipped", "fail_rate"])
        for s in sorted(stats.values(), key=lambda s: s.nodeid):
            writer.writerow(
                [
                    s.nodeid,
                    s.runs,
                    s.passed,
                    s.failed,
                    s.errored,
                    s.skipped,
                    f"{s.fail_rate:.6f}",
                ]
            )


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------


def collect_local(directory: Path) -> list[Path]:
    if not directory.is_dir():
        print(f"error: --local directory not found: {directory}", file=sys.stderr)
        sys.exit(2)
    return sorted(directory.rglob("*.xml"))


def collect_gh(workflow: str, branch: str, last_n: int) -> list[Path]:
    """Fetch the last N successful workflow run artefacts via gh CLI.

    Best-effort. Requires:
    * ``gh`` on PATH and authenticated (``gh auth status``)
    * the workflow uploads its JUnit XMLs as an artefact

    We download into a temp directory the caller is responsible for
    cleaning up; the returned paths point INTO that directory.
    """
    if shutil.which("gh") is None:
        print("error: gh CLI not on PATH; install it or use --local", file=sys.stderr)
        sys.exit(2)

    list_cmd = [
        "gh", "run", "list",
        "--workflow", workflow,
        "--branch", branch,
        "--limit", str(last_n),
        "--json", "databaseId,status,conclusion",
    ]
    try:
        out = subprocess.check_output(list_cmd, text=True)
    except subprocess.CalledProcessError as e:
        print(f"error: `gh run list` failed: {e}", file=sys.stderr)
        sys.exit(2)

    import json

    runs = json.loads(out)
    if not runs:
        print(
            f"warn: no runs of {workflow} on {branch}; nothing to aggregate",
            file=sys.stderr,
        )
        return []

    tmp = Path(tempfile.mkdtemp(prefix="flake-stats-"))
    print(f"  downloading artefacts into {tmp}", file=sys.stderr)
    for r in runs:
        rid = str(r["databaseId"])
        target = tmp / rid
        target.mkdir(parents=True, exist_ok=True)
        # `--name` left unset → download all artefacts. Some runs upload
        # nothing (failed early) so a non-zero rc here is fine.
        subprocess.call(
            ["gh", "run", "download", rid, "--dir", str(target)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    return sorted(tmp.rglob("*.xml"))


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def parse_argv(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="scripts/flake_stats.py",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument(
        "--local",
        type=Path,
        metavar="DIR",
        help="Aggregate every *.xml under DIR (recursive).",
    )
    src.add_argument(
        "--gh",
        action="store_true",
        help="Pull JUnit XMLs from the last --last successful CI runs via gh CLI.",
    )
    parser.add_argument(
        "--workflow",
        default="integration.yml",
        help="Workflow filename for --gh mode (default: integration.yml).",
    )
    parser.add_argument(
        "--branch",
        default="main",
        help="Branch filter for --gh mode (default: main).",
    )
    parser.add_argument(
        "--last",
        type=int,
        default=10,
        help="How many recent runs to aggregate in --gh mode (default: 10).",
    )
    parser.add_argument(
        "--print-csv",
        type=Path,
        metavar="FILE",
        help="Also write a per-test CSV to FILE.",
    )
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    ns = parse_argv(argv)
    xmls = collect_local(ns.local) if ns.local else collect_gh(ns.workflow, ns.branch, ns.last)

    if not xmls:
        print("no JUnit XMLs found", file=sys.stderr)
        return 2

    print(f"aggregating {len(xmls)} XML file(s)", file=sys.stderr)
    stats = aggregate(xmls)

    # Each XML is one pytest run; the per-test "runs" counter equals
    # the number of XMLs the test appeared in. Use the file count as
    # the reported "N runs" so the header doesn't depend on whether
    # tests are present in every file.
    rc = print_report(stats, runs=len(xmls))

    if ns.print_csv:
        write_csv(stats, ns.print_csv)
        print(f"   wrote CSV: {ns.print_csv}")

    return rc


if __name__ == "__main__":
    # Make the script importable as a module without running main() —
    # useful for unit tests that exercise aggregate() directly.
    if os.environ.get("FLAKE_STATS_NO_MAIN") != "1":
        sys.exit(main(sys.argv[1:]))
