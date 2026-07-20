"""Run one eval case: seed fake stack, score trace, write report."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from evals._support.dataset import EvalCase, load_case
from evals._support.fake_stack import SeedResult, seed_fake_stack
from evals._support.scorers import EvalScoreReport, score_case
from evals._support.trace import EvalTrace, ideal_trace_from_case

RESULTS_DIR = Path(__file__).resolve().parents[1] / "results"
DEFAULT_STACK_URL = "http://127.0.0.1:8080"


@dataclass
class EvalRunResult:
    case: EvalCase
    trace: EvalTrace
    score: EvalScoreReport
    seed: SeedResult | None = None
    report_path: Path | None = None
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case.id,
            "category": self.case.category,
            "prompt": self.case.prompt,
            "dry_run": self.score.dry_run,
            "passed": self.score.passed,
            "seed": asdict(self.seed) if self.seed else None,
            "trace": self.trace.to_dict(),
            "score": self.score.to_dict(),
            "meta": self.meta,
        }


def _timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def write_report(
    result: EvalRunResult,
    *,
    results_dir: Path = RESULTS_DIR,
    suffix: str | None = None,
) -> Path:
    results_dir.mkdir(parents=True, exist_ok=True)
    tag = suffix or ("dry" if result.score.dry_run else "run")
    path = results_dir / f"{_timestamp()}_{result.case.id}_{tag}.json"
    text = json.dumps(result.to_dict(), indent=2, ensure_ascii=False) + "\n"
    path.write_text(text, encoding="utf-8")
    result.report_path = path
    return path


def run_case(
    case_id: str,
    *,
    trace: EvalTrace | None = None,
    dry_run: bool = False,
    stack_url: str | None = None,
    seed: bool = True,
    write: bool = True,
    results_dir: Path = RESULTS_DIR,
    report_suffix: str | None = None,
    extra_meta: dict[str, Any] | None = None,
) -> EvalRunResult:
    """Execute (or dry-run) a single dataset case."""
    case = load_case(case_id)
    seed_result: SeedResult | None = None

    if seed and case.fake_setup and stack_url:
        seed_result = seed_fake_stack(stack_url, case.fake_setup)

    if trace is None:
        if dry_run:
            trace = ideal_trace_from_case(case)
        else:
            raise ValueError("trace is required unless dry_run=True")

    score = score_case(case, trace, dry_run=dry_run)
    result = EvalRunResult(
        case=case,
        trace=trace,
        score=score,
        seed=seed_result,
        meta={"stack_url": stack_url} if stack_url else {},
    )
    if extra_meta:
        result.meta.update(extra_meta)
    if write:
        write_report(result, results_dir=results_dir, suffix=report_suffix)
    return result


def format_summary(result: EvalRunResult) -> str:
    lines = [
        f"case={result.case.id} passed={result.score.passed} dry_run={result.score.dry_run}",
    ]
    if result.seed:
        lines.append(f"seed: jobs={result.seed.job_tokens}")
    for scorer in result.score.scorers:
        mark = "OK" if scorer.passed else "FAIL"
        lines.append(f"  [{mark}] {scorer.name}: {scorer.detail}")
    if result.report_path:
        lines.append(f"report: {result.report_path}")
    return "\n".join(lines)
