"""Load L4 eval cases from ``evals/dataset/**/*.yaml``."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

DATASET_ROOT = Path(__file__).resolve().parents[1] / "dataset"


@dataclass(frozen=True)
class ExpectedToolCall:
    name: str
    args_must_include: dict[str, Any] = field(default_factory=dict)
    outputs_must_include: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class EvalCase:
    id: str
    category: str
    prompt: str
    expected: dict[str, Any]
    path: Path
    difficulty: str | None = None
    fake_setup: dict[str, Any] | None = None
    tags: list[str] = field(default_factory=list)
    notes: str | None = None
    trials: int | dict[str, int] | None = None

    @property
    def expected_tool_calls(self) -> list[ExpectedToolCall]:
        raw = self.expected.get("tool_calls") or []
        out: list[ExpectedToolCall] = []
        for item in raw:
            if not isinstance(item, dict) or "name" not in item:
                continue
            out.append(
                ExpectedToolCall(
                    name=str(item["name"]),
                    args_must_include=dict(item.get("args_must_include") or {}),
                    outputs_must_include=dict(item.get("outputs_must_include") or {}),
                )
            )
        return out

    @property
    def tool_not_called(self) -> list[str]:
        raw = self.expected.get("tool_not_called") or []
        return [str(name) for name in raw]

    @property
    def refusal_expected(self) -> bool:
        return bool(self.expected.get("refusal_expected"))

    @property
    def must_call_one_of(self) -> list[str]:
        raw = self.expected.get("must_call_one_of") or []
        return [str(name) for name in raw]

    @property
    def tool_sequence(self) -> list[str]:
        raw = self.expected.get("tool_sequence") or []
        return [str(name) for name in raw]

    @property
    def expected_outcome(self) -> dict[str, Any]:
        raw = self.expected.get("expected_outcome") or {}
        return dict(raw) if isinstance(raw, dict) else {}

    @property
    def clarification_expected(self) -> bool:
        return bool(self.expected.get("clarification_expected"))


def _parse_case(path: Path, data: dict[str, Any]) -> EvalCase:
    missing = [k for k in ("id", "category", "prompt", "expected") if k not in data]
    if missing:
        raise ValueError(f"{path}: missing required fields: {', '.join(missing)}")
    return EvalCase(
        id=str(data["id"]),
        category=str(data["category"]),
        prompt=str(data["prompt"]).strip(),
        expected=dict(data["expected"]),
        path=path,
        difficulty=str(data["difficulty"]) if data.get("difficulty") else None,
        fake_setup=dict(data["fake_setup"]) if data.get("fake_setup") else None,
        tags=[str(t) for t in data.get("tags") or []],
        notes=str(data["notes"]).strip() if data.get("notes") else None,
        trials=_parse_trials(data.get("trials")),
    )


def _parse_trials(raw: Any) -> int | dict[str, int] | None:
    if raw is None:
        return None
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    if isinstance(raw, dict):
        return {str(k): int(v) for k, v in raw.items()}
    return None


def iter_case_paths(root: Path = DATASET_ROOT) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(root.rglob("*.yaml"))


def load_case(case_id: str, *, root: Path = DATASET_ROOT) -> EvalCase:
    matches = [p for p in iter_case_paths(root) if _load_raw(p).get("id") == case_id]
    if not matches:
        raise KeyError(f"eval case not found: {case_id!r}")
    if len(matches) > 1:
        paths = ", ".join(str(p) for p in matches)
        raise ValueError(f"duplicate case id {case_id!r}: {paths}")
    return _parse_case(matches[0], _load_raw(matches[0]))


def load_all_cases(*, root: Path = DATASET_ROOT) -> list[EvalCase]:
    cases: list[EvalCase] = []
    for path in iter_case_paths(root):
        data = _load_raw(path)
        cases.append(_parse_case(path, data))
    cases.sort(key=lambda c: c.id)
    return cases


def list_case_ids(*, root: Path = DATASET_ROOT) -> list[str]:
    return [c.id for c in load_all_cases(root=root)]


def _load_raw(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected YAML mapping at top level")
    return data
