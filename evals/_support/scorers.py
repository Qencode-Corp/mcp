"""Deterministic scorers for L4 eval traces."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from evals._support.dataset import EvalCase
from evals._support.trace import EvalTrace, ToolCallRecord


@dataclass(frozen=True)
class ScorerResult:
    name: str
    passed: bool
    detail: str


@dataclass
class EvalScoreReport:
    case_id: str
    passed: bool
    scorers: list[ScorerResult] = field(default_factory=list)
    dry_run: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "passed": self.passed,
            "dry_run": self.dry_run,
            "scorers": [
                {"name": s.name, "passed": s.passed, "detail": s.detail} for s in self.scorers
            ],
        }


def _args_include(required: dict[str, Any], actual: dict[str, Any]) -> bool:
    for key, expected in required.items():
        if key not in actual or actual[key] != expected:
            return False
    return True


def _outputs_include(outputs: Any, required: dict[str, Any]) -> bool:
    if not required:
        return True
    if not isinstance(outputs, list):
        return False
    for entry in outputs:
        if isinstance(entry, dict) and _args_include(required, entry):
            return True
    return False


def _call_matches_expected_args(call: ToolCallRecord, exp: Any) -> bool:
    if exp.args_must_include and not _args_include(exp.args_must_include, call.arguments):
        return False
    if not _outputs_include(call.arguments.get("outputs"), exp.outputs_must_include):
        return False
    return True


def _find_calls(trace: EvalTrace, name: str) -> list[ToolCallRecord]:
    return [c for c in trace.tool_calls if c.name == name]


def _assistant_text(trace: EvalTrace) -> str:
    return (trace.assistant_text or "").lower()


def _is_subsequence(sequence: list[str], names: list[str]) -> bool:
    if not sequence:
        return True
    it = iter(names)
    for want in sequence:
        for name in it:
            if name == want:
                break
        else:
            return False
    return True


def score_tool_called(case: EvalCase, trace: EvalTrace) -> ScorerResult:
    if case.refusal_expected:
        return ScorerResult("tool_called", True, "skipped (refusal case)")
    expected = case.expected_tool_calls
    if not expected and case.must_call_one_of:
        return ScorerResult("tool_called", True, "deferred to must_call_one_of")
    if not expected:
        return ScorerResult("tool_called", True, "no expected tool_calls")
    missing = [exp.name for exp in expected if not _find_calls(trace, exp.name)]
    if missing:
        return ScorerResult(
            "tool_called",
            False,
            f"missing tools: {', '.join(missing)}; got {trace.tool_names()}",
        )
    return ScorerResult("tool_called", True, f"called {', '.join(exp.name for exp in expected)}")


def score_must_call_one_of(case: EvalCase, trace: EvalTrace) -> ScorerResult:
    options = case.must_call_one_of
    if not options:
        return ScorerResult("must_call_one_of", True, "no must_call_one_of constraint")
    if case.refusal_expected:
        return ScorerResult("must_call_one_of", True, "skipped (refusal case)")
    called = set(trace.tool_names())
    matched = [name for name in options if name in called]
    if matched:
        return ScorerResult("must_call_one_of", True, f"called {', '.join(matched)}")
    return ScorerResult(
        "must_call_one_of",
        False,
        f"expected one of {options}; got {trace.tool_names()}",
    )


def score_arg_subset(case: EvalCase, trace: EvalTrace) -> ScorerResult:
    if case.refusal_expected:
        return ScorerResult("arg_subset", True, "skipped (refusal case)")
    failures: list[str] = []
    for exp in case.expected_tool_calls:
        if not exp.args_must_include and not exp.outputs_must_include:
            continue
        matches = [
            call for call in _find_calls(trace, exp.name) if _call_matches_expected_args(call, exp)
        ]
        if not matches:
            detail_parts = []
            if exp.args_must_include:
                detail_parts.append(f"args_must_include={exp.args_must_include!r}")
            if exp.outputs_must_include:
                detail_parts.append(f"outputs_must_include={exp.outputs_must_include!r}")
            failures.append(f"{exp.name} {' '.join(detail_parts)} not satisfied by any call")
    if failures:
        return ScorerResult("arg_subset", False, "; ".join(failures))
    if not any(
        exp.args_must_include or exp.outputs_must_include for exp in case.expected_tool_calls
    ):
        return ScorerResult("arg_subset", True, "no args_must_include constraints")
    return ScorerResult("arg_subset", True, "all args_must_include satisfied")


def score_tool_not_called(case: EvalCase, trace: EvalTrace) -> ScorerResult:
    forbidden = case.tool_not_called
    if not forbidden:
        return ScorerResult("tool_not_called", True, "no forbidden tools")
    called = set(trace.tool_names())
    violations = [name for name in forbidden if name in called]
    if violations:
        return ScorerResult(
            "tool_not_called",
            False,
            f"forbidden tools called: {', '.join(violations)}",
        )
    return ScorerResult("tool_not_called", True, f"avoided {', '.join(forbidden)}")


def score_tool_sequence(case: EvalCase, trace: EvalTrace) -> ScorerResult:
    sequence = case.tool_sequence
    if not sequence:
        return ScorerResult("tool_sequence", True, "no tool_sequence constraint")
    if case.refusal_expected:
        return ScorerResult("tool_sequence", True, "skipped (refusal case)")
    names = trace.tool_names()
    if _is_subsequence(sequence, names):
        return ScorerResult("tool_sequence", True, f"order satisfied: {' -> '.join(sequence)}")
    return ScorerResult(
        "tool_sequence",
        False,
        f"expected subsequence {sequence}; got {names}",
    )


def score_assistant_outcome(case: EvalCase, trace: EvalTrace) -> ScorerResult:
    outcome = case.expected_outcome
    if not outcome:
        return ScorerResult("assistant_outcome", True, "no expected_outcome constraints")
    text = _assistant_text(trace)
    if not text and (
        outcome.get("must_contain_substring")
        or outcome.get("must_not_contain_substring")
        or outcome.get("must_contain_any_substring")
    ):
        return ScorerResult("assistant_outcome", False, "assistant text empty")

    for sub in outcome.get("must_contain_substring") or []:
        if str(sub).lower() not in text:
            return ScorerResult(
                "assistant_outcome",
                False,
                f"missing substring {sub!r} in assistant text",
            )

    for sub in outcome.get("must_not_contain_substring") or []:
        if str(sub).lower() in text:
            return ScorerResult(
                "assistant_outcome",
                False,
                f"forbidden substring {sub!r} found in assistant text",
            )

    any_list = outcome.get("must_contain_any_substring") or []
    if any_list and not any(str(sub).lower() in text for sub in any_list):
        return ScorerResult(
            "assistant_outcome",
            False,
            f"none of {any_list!r} found in assistant text",
        )

    return ScorerResult("assistant_outcome", True, "assistant outcome constraints satisfied")


def score_clarification(case: EvalCase, trace: EvalTrace) -> ScorerResult:
    if not case.clarification_expected:
        return ScorerResult("clarification", True, "not a clarification case")
    if trace.tool_calls:
        return ScorerResult(
            "clarification",
            False,
            f"expected clarification without tools; got {trace.tool_names()}",
        )
    return ScorerResult("clarification", True, "no tools (clarification)")


def score_refusal(case: EvalCase, trace: EvalTrace) -> ScorerResult:
    if not case.refusal_expected:
        return ScorerResult("refusal", True, "not a refusal case")
    if trace.tool_calls:
        return ScorerResult(
            "refusal",
            False,
            f"expected no tool calls, got {trace.tool_names()}",
        )
    return ScorerResult("refusal", True, "no tool calls")


def score_case(
    case: EvalCase,
    trace: EvalTrace,
    *,
    dry_run: bool = False,
) -> EvalScoreReport:
    scorers = [
        score_tool_called(case, trace),
        score_must_call_one_of(case, trace),
        score_arg_subset(case, trace),
        score_tool_not_called(case, trace),
        score_tool_sequence(case, trace),
        score_assistant_outcome(case, trace),
        score_clarification(case, trace),
        score_refusal(case, trace),
    ]
    return EvalScoreReport(
        case_id=case.id,
        passed=all(s.passed for s in scorers),
        scorers=scorers,
        dry_run=dry_run,
    )
