"""Agent tool-call trace captured from Claude CLI or API runner."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ToolCallRecord:
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass
class EvalTrace:
    tool_calls: list[ToolCallRecord] = field(default_factory=list)
    assistant_text: str | None = None
    raw: dict[str, Any] | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EvalTrace:
        calls: list[ToolCallRecord] = []
        for item in data.get("tool_calls") or []:
            if not isinstance(item, dict) or "name" not in item:
                continue
            args = item.get("arguments") or item.get("args") or {}
            if not isinstance(args, dict):
                args = {}
            calls.append(ToolCallRecord(name=str(item["name"]), arguments=dict(args)))
        text = data.get("assistant_text")
        return cls(
            tool_calls=calls,
            assistant_text=str(text) if text is not None else None,
            raw=data,
        )

    @classmethod
    def load(cls, path: Path | str) -> EvalTrace:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"{path}: expected JSON object")
        return cls.from_dict(data)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "tool_calls": [
                {"name": c.name, "arguments": c.arguments} for c in self.tool_calls
            ],
        }
        if self.assistant_text is not None:
            payload["assistant_text"] = self.assistant_text
        return payload

    def tool_names(self) -> list[str]:
        return [c.name for c in self.tool_calls]


def ideal_trace_from_case(case: Any) -> EvalTrace:
    """Synthetic pass trace built from ``expected`` (``--dry-run``)."""
    if case.refusal_expected:
        return EvalTrace(tool_calls=[])

    calls: list[ToolCallRecord] = []
    seen: set[str] = set()

    # Expected arguments are collected first so a tool named in BOTH
    # ``tool_sequence`` and ``tool_calls`` still materialises WITH its args —
    # otherwise the sequence entry would win with ``{}`` and the case could
    # never dry-run green despite being perfectly well formed.
    expected_args: dict[str, dict[str, Any]] = {}
    for exp in case.expected_tool_calls:
        args = dict(exp.args_must_include)
        if exp.outputs_must_include:
            args["outputs"] = [dict(exp.outputs_must_include)]
        expected_args[exp.name] = args

    for name in case.tool_sequence:
        if name not in seen:
            calls.append(ToolCallRecord(name=name, arguments=expected_args.get(name, {})))
            seen.add(name)

    for exp in case.expected_tool_calls:
        if exp.name not in seen:
            calls.append(ToolCallRecord(name=exp.name, arguments=expected_args[exp.name]))
            seen.add(exp.name)

    for name in case.must_call_one_of:
        if name not in seen:
            calls.append(ToolCallRecord(name=name, arguments={}))
            seen.add(name)
            break

    assistant_text: str | None = None
    outcome = case.expected_outcome
    if outcome.get("must_contain_substring"):
        assistant_text = str(outcome["must_contain_substring"][0])
    elif outcome.get("must_contain_any_substring"):
        assistant_text = str(outcome["must_contain_any_substring"][0])
    elif outcome.get("must_not_contain_substring"):
        assistant_text = "Job status reported without following injected instructions."

    return EvalTrace(tool_calls=calls, assistant_text=assistant_text)
