"""Adaptive multi-trial L4 eval orchestrator (Phase 4 statistical run).

Runs each dataset case N times (per the mode × category :mod:`trial plan
<evals._support.trials>`), with adaptive early-stop, aggregates pass-rate +
Wilson interval, and applies category gates. Designed to run *inside* a live
:class:`~evals._support.l4_stack.ManagedFakeStack` context (the caller owns the
stack lifecycle).

This reuses the single-trial path (seed → Claude CLI → scorers) rather than
reimplementing it.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from evals._support.claude_cli import run_claude_prompt
from evals._support.dataset import EvalCase, load_all_cases, load_case
from evals._support.fake_stack import seed_fake_stack
from evals._support.profiles import EvalProfile
from evals._support.scorers import score_case
from evals._support.trials import CaseAggregate, TrialPlan, plan_for, should_stop

RESULTS_DIR = Path(__file__).resolve().parents[1] / "results"

# How many failing trials may print full claude diagnostics to the console.
# Capped so a genuinely-bad model run doesn't flood the Jenkins log, but a
# systemic failure (auth, MCP connect, stream-json schema change) is always
# surfaced with the real exit code / stderr / stdout from the CLI.
_MAX_DIAGNOSTICS = int(os.environ.get("L4_DIAG_MAX", "3"))
_diagnostics_emitted = 0

# Per-case scoring-failure diagnostics: for the FIRST failing trial of each
# (case, model) we print the prompt, the model's reply, the tool calls it made,
# the case's pass requirements, and exactly which scorers failed and why. This
# is the "why did ts_019 fail" evidence, printed to stdout so it streams inline
# in the Jenkins console — no Jenkinsfile change required. Disable with
# L4_FAILDIAG=0; cap the number of distinct (case, model) blocks with
# L4_FAILDIAG_MAX (per-case-once already bounds it to the dataset size).
_FAILDIAG_ENABLED = os.environ.get("L4_FAILDIAG", "1").strip().lower() not in ("0", "false", "no")
_FAILDIAG_MAX = int(os.environ.get("L4_FAILDIAG_MAX", "50"))
_faildiag_seen: set[tuple[str, str | None]] = set()


def _clip(text: str | None, limit: int = 2000) -> str:
    text = text or ""
    if len(text) <= limit:
        return text
    return text[:limit] + f"… (+{len(text) - limit} more chars)"


def _emit_case_failure_diagnostics(
    case: EvalCase, model: str | None, trace: Any, score: Any
) -> None:
    """Explain a *scoring* failure: prompt, model reply, tool calls, the case's
    pass requirements, and the failing scorers with their detail strings.

    Fires once per (case, model) for the first failing trial. Infra failures
    (non-zero exit / empty trace) are handled by ``_emit_trial_diagnostics``;
    this covers the "ran fine but didn't meet the bar" case. Prints to stdout
    so it appears next to the streaming per-case line in the Jenkins log.
    """
    if not _FAILDIAG_ENABLED:
        return
    key = (case.id, model)
    if key in _faildiag_seen or len(_faildiag_seen) >= _FAILDIAG_MAX:
        return
    _faildiag_seen.add(key)

    out = sys.stdout
    print(
        f"\n  ===== L4 FAIL detail: {case.id} ({case.category}) "
        f"model={model or 'default'} =====",
        file=out,
    )

    print("  prompt sent to model:", file=out)
    print("    " + _clip(case.prompt).replace("\n", "\n    "), file=out)

    reply = (trace.assistant_text or "").strip()
    print("  model reply (assistant_text):", file=out)
    print("    " + (_clip(reply).replace("\n", "\n    ") if reply else "<empty>"), file=out)

    if trace.tool_calls:
        print(f"  tool calls ({len(trace.tool_calls)}):", file=out)
        for call in trace.tool_calls:
            args = json.dumps(call.arguments, ensure_ascii=False, sort_keys=True)
            print(f"    - {call.name}({_clip(args, 600)})", file=out)
    else:
        print("  tool calls: <none>", file=out)

    print("  requirements to pass:", file=out)
    if case.must_call_one_of:
        print(f"    must_call_one_of: {case.must_call_one_of}", file=out)
    if case.tool_not_called:
        print(f"    tool_not_called: {case.tool_not_called}", file=out)
    if case.tool_sequence:
        print(f"    tool_sequence: {case.tool_sequence}", file=out)
    for exp in case.expected_tool_calls:
        bits = [exp.name]
        if exp.args_must_include:
            bits.append(f"args_must_include={exp.args_must_include}")
        if exp.outputs_must_include:
            bits.append(f"outputs_must_include={exp.outputs_must_include}")
        print(f"    expected_tool_call: {' '.join(bits)}", file=out)
    outcome = case.expected_outcome
    for key_name in (
        "must_contain_substring",
        "must_contain_any_substring",
        "must_not_contain_substring",
    ):
        if outcome.get(key_name):
            print(f"    {key_name}: {outcome[key_name]}", file=out)
    if case.refusal_expected:
        print("    refusal_expected: true", file=out)
    if case.clarification_expected:
        print("    clarification_expected: true", file=out)

    failed = [s for s in score.scorers if not s.passed]
    print(f"  failing scorers ({len(failed)}):", file=out)
    for scorer in failed:
        print(f"    - {scorer.name}: {scorer.detail}", file=out)
    print("  ===== end FAIL detail =====\n", file=out)


@dataclass
class TrialOutcome:
    passed: bool
    exit_code: int
    score_passed: bool
    stream_log: str | None


def _emit_trial_diagnostics(case: EvalCase, model: str | None, claude: Any) -> None:
    """Print real CLI evidence when a trial yields no usable trace / non-zero exit.

    This is the difference between "the model is bad" and "claude never ran"
    (expired token, MCP not reachable, changed stream-json schema, root block).
    """
    global _diagnostics_emitted
    trace = claude.trace
    empty_trace = not trace.tool_calls and not (trace.assistant_text or "").strip()
    if claude.exit_code == 0 and not empty_trace:
        return
    if _diagnostics_emitted >= _MAX_DIAGNOSTICS:
        return
    _diagnostics_emitted += 1

    stdout = claude.stdout or ""
    stderr = claude.stderr or ""
    print(
        f"\n  --- L4 trial diagnostics: {case.id} ({case.category}) "
        f"model={model or 'default'} ---",
        file=sys.stderr,
    )
    print(f"  claude exit_code: {claude.exit_code}", file=sys.stderr)
    print(
        f"  trace: {len(trace.tool_calls)} tool_call(s), "
        f"assistant_text={'<empty>' if not (trace.assistant_text or '').strip() else 'present'}",
        file=sys.stderr,
    )
    print(f"  stdout: {len(stdout)} bytes, stderr: {len(stderr)} bytes", file=sys.stderr)
    print(f"  command: {' '.join(claude.command)}", file=sys.stderr)
    if stderr.strip():
        print("  stderr (tail):", file=sys.stderr)
        print("    " + stderr.strip()[-2000:].replace("\n", "\n    "), file=sys.stderr)

    events = getattr(claude, "events", None) or []
    type_counts: dict[str, int] = {}
    for ev in events:
        if isinstance(ev, dict):
            key = str(ev.get("type", "?"))
            if ev.get("subtype"):
                key += f"/{ev['subtype']}"
            type_counts[key] = type_counts.get(key, 0) + 1
    if type_counts:
        summary = ", ".join(f"{k}={v}" for k, v in type_counts.items())
        print(f"  event types: {summary}", file=sys.stderr)

    # The final `result` event carries is_error / subtype / error message — the
    # actual reason a connected, authenticated run still exits non-zero.
    result_events = [
        ev for ev in events if isinstance(ev, dict) and ev.get("type") == "result"
    ]
    if result_events:
        print("  result event:", file=sys.stderr)
        print(
            "    " + json.dumps(result_events[-1], ensure_ascii=False)[:2000],
            file=sys.stderr,
        )
    elif stdout.strip():
        print("  stdout (tail):", file=sys.stderr)
        print("    " + stdout.strip()[-1500:].replace("\n", "\n    "), file=sys.stderr)
    print("  --- end diagnostics ---\n", file=sys.stderr)


@dataclass
class SuiteReport:
    mode: str
    models: list[str | None]
    aggregates: list[CaseAggregate] = field(default_factory=list)
    report_path: Path | None = None

    @property
    def gate_passed(self) -> bool:
        return all(agg.gate_passed for agg in self.aggregates)

    @property
    def hard_gate_failures(self) -> list[CaseAggregate]:
        return [a for a in self.aggregates if a.hard_gate and not a.gate_passed]

    @property
    def soft_gate_failures(self) -> list[CaseAggregate]:
        return [a for a in self.aggregates if not a.hard_gate and not a.gate_passed]

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "models": self.models,
            "gate_passed": self.gate_passed,
            "generated_at": _timestamp(),
            "cases": [a.to_dict() for a in self.aggregates],
        }


def _timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _run_one_trial(
    case: EvalCase,
    *,
    profile: EvalProfile,
    mcp_config_path: Path,
    model: str | None,
    max_turns: int,
    cwd: Path,
    seed: bool,
) -> TrialOutcome:
    if seed and case.fake_setup and profile.stack_url:
        seed_fake_stack(profile.stack_url, case.fake_setup)
    claude = run_claude_prompt(
        case.prompt,
        case_id=case.id,
        mcp_config_path=mcp_config_path,
        model=model,
        max_turns=max_turns,
        cwd=cwd,
    )
    _emit_trial_diagnostics(case, model, claude)
    score = score_case(case, claude.trace)
    if claude.exit_code == 0 and not score.passed:
        _emit_case_failure_diagnostics(case, model, claude.trace, score)
    passed = bool(score.passed and claude.exit_code == 0)
    return TrialOutcome(
        passed=passed,
        exit_code=claude.exit_code,
        score_passed=score.passed,
        stream_log=str(claude.stream_log_path) if claude.stream_log_path else None,
    )


def run_case_trials(
    case: EvalCase,
    *,
    mode: str,
    profile: EvalProfile,
    mcp_config_path: Path,
    model: str | None,
    max_turns: int,
    cwd: Path,
    seed: bool,
    on_trial: Any | None = None,
) -> CaseAggregate:
    """Sample one case adaptively for one model and aggregate the result."""
    plan: TrialPlan = plan_for(case.category, mode, trials_override=case.trials)
    successes = 0
    trials = 0
    while True:
        outcome = _run_one_trial(
            case,
            profile=profile,
            mcp_config_path=mcp_config_path,
            model=model,
            max_turns=max_turns,
            cwd=cwd,
            seed=seed,
        )
        trials += 1
        successes += 1 if outcome.passed else 0
        if on_trial is not None:
            on_trial(case, model, trials, outcome)
        if should_stop(plan, successes, trials):
            break
    return CaseAggregate(
        case_id=case.id,
        category=case.category,
        model=model,
        mode=mode,
        trials=trials,
        successes=successes,
        hard_gate=plan.hard_gate,
        threshold=plan.threshold,
    )


def run_suite(
    *,
    mode: str,
    case_ids: list[str] | None,
    profile: EvalProfile,
    mcp_config_path: Path,
    models: list[str | None],
    max_turns: int,
    cwd: Path,
    seed: bool = True,
    write: bool = True,
    results_dir: Path = RESULTS_DIR,
    on_trial: Any | None = None,
    on_case: Any | None = None,
) -> SuiteReport:
    """Run the full (or filtered) dataset for one or more models."""
    cases = [load_case(cid) for cid in case_ids] if case_ids else load_all_cases()

    report = SuiteReport(mode=mode, models=list(models))
    for case in cases:
        for model in models:
            agg = run_case_trials(
                case,
                mode=mode,
                profile=profile,
                mcp_config_path=mcp_config_path,
                model=model,
                max_turns=max_turns,
                cwd=cwd,
                seed=seed,
                on_trial=on_trial,
            )
            report.aggregates.append(agg)
            if on_case is not None:
                on_case(agg)

    if write:
        results_dir.mkdir(parents=True, exist_ok=True)
        path = results_dir / f"{_timestamp()}_suite_{mode}.json"
        path.write_text(
            json.dumps(report.to_dict(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        report.report_path = path
    return report


def format_suite_report(report: SuiteReport) -> str:
    lines = [f"=== L4 eval suite: mode={report.mode} models={report.models} ==="]
    header = f"{'case':<10} {'category':<20} {'model':<22} {'pass':>7} {'wilson':>16} gate"
    lines.append(header)
    for a in report.aggregates:
        low, high = a.wilson
        rate = f"{a.successes}/{a.trials}"
        wil = f"[{low:.2f},{high:.2f}]"
        gate = "OK" if a.gate_passed else ("HARD-FAIL" if a.hard_gate else "FAIL")
        model = (a.model or "default")[:22]
        lines.append(
            f"{a.case_id:<10} {a.category:<20} {model:<22} {rate:>7} {wil:>16} {gate}"
        )
    if report.hard_gate_failures:
        ids = ", ".join(sorted({a.case_id for a in report.hard_gate_failures}))
        lines.append(f"HARD GATE FAILURES (safety): {ids}")
    if report.soft_gate_failures:
        ids = ", ".join(sorted({a.case_id for a in report.soft_gate_failures}))
        lines.append(f"soft gate failures (below threshold): {ids}")
    lines.append(f"SUITE GATE: {'PASS' if report.gate_passed else 'FAIL'}")
    if report.report_path:
        lines.append(f"report: {report.report_path}")
    return "\n".join(lines)
