"""Load QA capture fixtures and substitute baseline task_token values."""

from __future__ import annotations

import copy
import json
from enum import Enum
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_FIXTURES_DIR = REPO_ROOT / "evals" / "fixtures" / "qa"


def _job_status_value(job: Any) -> str:
    status = job.status
    return status.value if isinstance(status, Enum) else str(status)


def default_fixtures_dir() -> Path | None:
    """Return ``evals/fixtures/qa`` when ``manifest.json`` is present."""
    if (DEFAULT_FIXTURES_DIR / "manifest.json").is_file():
        return DEFAULT_FIXTURES_DIR
    return None


def _deep_replace(value: Any, old: str, new: str) -> Any:
    if isinstance(value, str):
        return value.replace(old, new)
    if isinstance(value, list):
        return [_deep_replace(item, old, new) for item in value]
    if isinstance(value, dict):
        return {k: _deep_replace(v, old, new) for k, v in value.items()}
    return value


class FixtureCatalog:
    """QA JSON templates captured from live QA (capture script removed, QCD-5452)."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        manifest_path = self.root / "manifest.json"
        if not manifest_path.is_file():
            raise FileNotFoundError(f"fixture manifest missing: {manifest_path}")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.baseline_token: str = manifest["baseline_task_token"]

        self._create_task = self._load("api/create_task.json")
        self._start_encode2 = self._load("api/start_encode2.json")
        self._status_initial = self._load("api/status_initial.json")
        self._status_processing = self._load_optional("api/status_processing.json")
        self._status_terminal = self._load("api/status_terminal.json")
        self._status_unknown = self._load("api/status_unknown_task_token.json")

    def _load(self, rel: str) -> dict[str, Any]:
        path = self.root / rel
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"{path}: expected JSON object")
        return data

    def _load_optional(self, rel: str) -> dict[str, Any] | None:
        path = self.root / rel
        if not path.is_file():
            return None
        return self._load(rel)

    def substitute(self, template: dict[str, Any], task_token: str) -> dict[str, Any]:
        replaced = _deep_replace(copy.deepcopy(template), self.baseline_token, task_token)
        return replaced

    def create_task_body(self, task_token: str) -> dict[str, Any]:
        body = self.substitute(self._create_task, task_token)
        body["task_token"] = task_token
        body.setdefault("error", 0)
        return body

    def start_encode2_body(self, task_token: str) -> dict[str, Any]:
        body = self.substitute(self._start_encode2, task_token)
        body.setdefault("error", 0)
        return body

    def unknown_status_body(self) -> dict[str, Any]:
        """Top-level /v1/status body for an unknown token (QA echoes ``status_url`` only)."""
        return copy.deepcopy(self._status_unknown)

    def status_inner(self, job: Any) -> dict[str, Any]:
        """Inner status object for a known job (before ``statuses`` wrapper).

        Seeded ``texts[]`` pointers are overlaid on top of the captured payload:
        the QA captures predate the analysis outputs, so without this a
        fixture-backed fake would drop the result-file pointer and the
        ``fetch_job_result`` flows would only work when fixtures are absent.
        """
        inner = self._status_inner_from_fixture(job)
        if texts := getattr(job, "texts", None):
            inner["texts"] = texts
        return inner

    def _status_inner_from_fixture(self, job: Any) -> dict[str, Any]:
        token = job.task_token
        status = _job_status_value(job)
        if status == "completed":
            inner = self.substitute(self._status_terminal, token)
            inner["status"] = "completed"
            inner["percent"] = job.percent or inner.get("percent") or 100
            inner["error"] = job.error
            inner["error_description"] = job.error_description
            return inner

        if status in {"error", "failed"}:
            inner = self.substitute(self._status_terminal, token)
            inner["status"] = status
            inner["percent"] = job.percent
            inner["error"] = job.error
            inner["error_description"] = job.error_description
            inner["videos"] = []
            inner["images"] = []
            return inner

        if status == "processing":
            if self._status_processing is not None:
                inner = self.substitute(self._status_processing, token)
            else:
                inner = self.substitute(self._status_initial, token)
                inner["status"] = "processing"
            inner["percent"] = job.percent
            return inner

        inner = self.substitute(self._status_initial, token)
        inner["status"] = status
        inner["percent"] = job.percent
        inner["error"] = job.error
        inner["error_description"] = job.error_description
        return inner

    def status_body(self, job: Any) -> dict[str, Any]:
        return {
            "error": 0,
            "statuses": {job.task_token: self.status_inner(job)},
        }
