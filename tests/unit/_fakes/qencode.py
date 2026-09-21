"""Stateful in-memory fake for the Qencode Transcoding HTTP API.

Used with ``respx`` at the ``httpx`` boundary so ``QencodeClient`` runs unmodified.
Records every POST for request assertions in tool unit tests.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from posixpath import splitext
from typing import Any
from urllib.parse import parse_qsl, urlparse

import httpx
import respx

from .fixture_catalog import DEFAULT_FIXTURES_DIR, FixtureCatalog, default_fixtures_dir

TERMINAL_STATUSES = frozenset({"completed", "error", "failed"})

# Folder the fake serves result FILES from (QCD-4560). Analysis / transcript
# outputs put their deliverable in a file and the status only points at it, so
# ``fetch_job_result`` needs a real https URL to GET. A hostname (not an IP) on
# a non-banned domain so ``assert_safe_result_url`` lets it through.
RESULT_BASE_URL = "https://fake.qencode.test/results"

_CONTENT_TYPE_BY_EXT: dict[str, str] = {
    ".json": "application/json",
    ".txt": "text/plain",
    ".srt": "application/x-subrip",
    ".vtt": "text/vtt",
    ".xml": "application/xml",
}

# Deliverable a completed analysis output leaves behind: output type → (file
# name, body). Bodies are deliberately tiny and obviously synthetic; what
# matters is that the file EXISTS and carries the answer, because that is where
# the real API puts it.
_ANALYSIS_ARTIFACTS: dict[str, tuple[str, str]] = {
    "ai_detection": ("ai_detection.json", '{"verdict": "REAL", "confidence": 0.91}'),
    "speech_to_text": ("transcript.txt", "Synthetic transcript served by the fake stack.\n"),
    "metadata": ("metadata.json", '{"format": {"duration": "5.759"}}'),
    "vmaf": ("vmaf.json", '{"vmaf": {"mean": 93.4}}'),
}

# ``video_intelligence`` names its file after the requested mode.
_VI_ARTIFACTS: dict[str, tuple[str, str]] = {
    "categorization": (
        "categorization.json",
        '{"categories": [{"name": "Nature & Travel", "rating": 0.88}]}',
    ),
    "description": (
        "description.json",
        '{"description": "A short synthetic clip used by the fake stack."}',
    ),
    "search": ("search.json", '{"result": [{"start": 3, "end": 7, "rank": 1}]}'),
    "moderation": ("moderation.json", '{"result": {"flagged": false}}'),
    "custom": ("custom.json", '{"result": "Synthetic custom analysis answer."}'),
}


def _analysis_artifacts(query: dict[str, Any] | None) -> list[tuple[str, str, str]]:
    """``(output, file name, body)`` for every text-producing output in ``query``."""
    formats = (query or {}).get("format")
    if not isinstance(formats, list):
        return []
    found: list[tuple[str, str, str]] = []
    for entry in formats:
        if not isinstance(entry, dict):
            continue
        output = str(entry.get("output", ""))
        if output == "video_intelligence":
            mode = str(entry.get("mode") or "categorization")
            name, body = _VI_ARTIFACTS.get(mode, _VI_ARTIFACTS["categorization"])
            found.append((output, name, body))
        elif output in _ANALYSIS_ARTIFACTS:
            name, body = _ANALYSIS_ARTIFACTS[output]
            found.append((output, name, body))
    return found


class JobStatus(str, Enum):
    QUEUED = "queued"
    PROCESSING = "processing"
    COMPLETED = "completed"
    ERROR = "error"
    FAILED = "failed"


@dataclass
class Job:
    task_token: str
    session_token: str
    status: JobStatus = JobStatus.QUEUED
    query: dict[str, Any] | None = None
    payload: str | None = None
    percent: int = 0
    error: int = 0
    error_description: str | None = None
    videos: list[dict[str, Any]] = field(default_factory=list)
    texts: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class RecordedCall:
    path: str
    data: dict[str, Any]


@dataclass
class _PendingError:
    http_status: int = 200
    error_code: int = 1
    message: str = "fake API error"


@dataclass
class _PendingHttp:
    status_code: int
    json_body: dict[str, Any] | None = None
    text: str = ""
    headers: dict[str, str] | None = None
    raise_exc: Exception | None = None


class FakeQencode:
    """Minimal Qencode API simulator: create_task → start_encode2 → status polls."""

    def __init__(
        self,
        *,
        auto_complete_after_polls: int = 1,
        fixtures_dir: Path | str | None = None,
    ) -> None:
        self.auto_complete_after_polls = max(1, auto_complete_after_polls)
        self.jobs: dict[str, Job] = {}
        self.calls: list[RecordedCall] = []
        self.result_files: dict[str, tuple[str, str]] = {}
        self._status_polls: dict[str, int] = {}
        self._pending_errors: dict[str, _PendingError] = {}
        self._pending_http: dict[str, list[_PendingHttp]] = {}
        self._catalog: FixtureCatalog | None = None
        if fixtures_dir == "auto":
            resolved = default_fixtures_dir()
        elif fixtures_dir is not None:
            resolved = Path(fixtures_dir)
        else:
            resolved = None
        if resolved is not None:
            self._catalog = FixtureCatalog(resolved)

    @classmethod
    def from_qa_fixtures(cls, *, auto_complete_after_polls: int = 2) -> FakeQencode:
        """Fake backed by ``evals/fixtures/qa/`` (must exist locally)."""
        if default_fixtures_dir() is None:
            raise FileNotFoundError(
                f"QA fixtures not found under {DEFAULT_FIXTURES_DIR}. "
                "Run scripts/capture_qa_fixtures.py on QA and copy JSON locally."
            )
        return cls(auto_complete_after_polls=auto_complete_after_polls, fixtures_dir="auto")

    def reset(self) -> None:
        self.jobs.clear()
        self.calls.clear()
        self.result_files.clear()
        self._status_polls.clear()
        self._pending_errors.clear()
        self._pending_http.clear()

    def queue_error(
        self,
        path: str,
        *,
        error_code: int,
        message: str = "fake API error",
        http_status: int = 200,
    ) -> None:
        """Next request to ``path`` (e.g. ``/v1/create_task``) returns this API error."""
        self._pending_errors[path] = _PendingError(http_status, error_code, message)

    def queue_http(
        self,
        path: str,
        *,
        status_code: int = 200,
        json_body: dict[str, Any] | None = None,
        text: str = "",
        headers: dict[str, str] | None = None,
        raise_exc: Exception | None = None,
    ) -> None:
        """Append a response (or exception) for the next request to ``path``."""
        self._pending_http.setdefault(path, []).append(
            _PendingHttp(status_code, json_body, text, headers, raise_exc)
        )

    def set_job_status(
        self,
        task_token: str,
        status: JobStatus,
        *,
        percent: int | None = None,
        error: int = 0,
        error_description: str | None = None,
    ) -> None:
        job = self._require_job(task_token)
        job.status = status
        if percent is not None:
            job.percent = percent
        job.error = error
        job.error_description = error_description

    def register_job(
        self,
        task_token: str,
        session_token: str,
        status: JobStatus = JobStatus.QUEUED,
        *,
        percent: int = 0,
        error: int = 0,
        error_description: str | None = None,
    ) -> None:
        """Pre-seed a job (eval ``fake_setup``) without ``create_task``."""
        self.jobs[task_token] = Job(
            task_token=task_token,
            session_token=session_token,
            status=status,
            percent=percent,
            error=error,
            error_description=error_description,
        )
        self._status_polls[task_token] = 0

    def add_result_file(
        self,
        path: str,
        body: str,
        *,
        content_type: str | None = None,
    ) -> str:
        """Serve ``body`` at ``RESULT_BASE_URL/path``; returns the full URL.

        Backs ``fetch_job_result`` tests: the tool GETs the file itself, so the
        fake needs to answer a real https request rather than only describe the
        file in a status payload.
        """
        key = path.strip("/")
        if content_type is None:
            content_type = _CONTENT_TYPE_BY_EXT.get(
                splitext(key)[1].lower(), "application/octet-stream"
            )
        self.result_files[key] = (body, content_type)
        return f"{RESULT_BASE_URL}/{key}"

    def add_text_output(
        self,
        task_token: str,
        *,
        kind: str,
        name: str,
        content: str,
        meta: dict[str, Any] | None = None,
    ) -> str:
        """Attach a ``texts[]`` entry to a job and serve its file. Returns the file URL.

        Mirrors the real upstream shape: the entry carries the FOLDER in ``url``
        and the filename in ``storage.names.<ext>``, so a caller has to join
        them to reach the deliverable. ``meta`` defaults to the all-``null``
        summary the API really returns for a successful analysis job — the exact
        shape that makes a careless agent report "empty".
        """
        job = self._require_job(task_token)
        folder = f"{task_token}/{kind}/1-0"
        url = self.add_result_file(f"{folder}/{name}", content)
        ext = splitext(name)[1].lower().lstrip(".")
        job.texts.append(
            {
                "url": f"{RESULT_BASE_URL}/{folder}",
                "storage": {"names": {ext: name}},
                "meta": meta if meta is not None else {"categories": None, "result": None},
            }
        )
        return url

    def register_respx(self, router: respx.MockRouter, base_url: str) -> None:
        """Attach this fake to all POSTs under ``base_url`` (form-encoded bodies)."""
        base = base_url.rstrip("/")

        def handler(request: httpx.Request) -> httpx.Response:
            path = urlparse(str(request.url)).path
            body = request.content.decode() if request.content else ""
            data = {k: v for k, v in parse_qsl(body)}
            self.calls.append(RecordedCall(path=path, data=dict(data)))
            queue = self._pending_http.get(path) or []
            if queue:
                pending = queue.pop(0)
                if pending.raise_exc is not None:
                    raise pending.raise_exc
                if pending.json_body is not None:
                    return httpx.Response(
                        pending.status_code, json=pending.json_body, headers=pending.headers
                    )
                return httpx.Response(
                    pending.status_code, text=pending.text, headers=pending.headers
                )
            http_status, payload, headers = self.handle(path, data, _record=False)
            if isinstance(payload, str):
                return httpx.Response(http_status, text=payload, headers=headers)
            return httpx.Response(http_status, json=payload, headers=headers)

        router.post(url=re.compile(rf"^{re.escape(base)}/.*")).mock(side_effect=handler)

        def master_handler(request: httpx.Request) -> httpx.Response:
            parsed = urlparse(str(request.url))
            body = request.content.decode() if request.content else ""
            data = {k: v for k, v in parse_qsl(body)}
            self.calls.append(RecordedCall(path=parsed.path, data=dict(data)))
            task_token = parsed.path.rsplit("/", 1)[-1]
            return httpx.Response(200, json=self._detailed_status(task_token))

        # The per-job master ``status_url`` returned by ``_start_encode2`` /
        # ``_status`` lives on a different host than ``base`` — wire it so
        # ``get_job_status_detailed`` can follow it in unit tests.
        router.post(url=re.compile(r"^https://fake\.qencode\.test/status/.*")).mock(
            side_effect=master_handler
        )

        def result_handler(request: httpx.Request) -> httpx.Response:
            path = urlparse(str(request.url)).path
            self.calls.append(RecordedCall(path=path, data={}))
            key = path.removeprefix("/results/")
            entry = self.result_files.get(key)
            if entry is None:
                return httpx.Response(404, text=f"no such result file: {key}")
            body, content_type = entry
            return httpx.Response(200, text=body, headers={"content-type": content_type})

        # Result FILES are GETs, not POSTs, and sit on the storage host rather
        # than the API base — the surface ``fetch_job_result`` reads.
        router.get(url=re.compile(r"^https://fake\.qencode\.test/results/.*")).mock(
            side_effect=result_handler
        )

    def handle(
        self,
        path: str,
        data: dict[str, Any],
        *,
        _record: bool = True,
    ) -> tuple[int, dict[str, Any] | str, dict[str, str] | None]:
        if _record:
            self.calls.append(RecordedCall(path=path, data=dict(data)))

        if pending := self._pending_errors.pop(path, None):
            return (
                pending.http_status,
                {"error": pending.error_code, "message": pending.message},
                None,
            )

        if path == "/v1/create_task":
            return 200, self._create_task(data), None
        if path == "/v1/start_encode2":
            return 200, self._start_encode2(data), None
        if path == "/v1/status":
            return 200, self._status(data), None

        return 404, {"error": 14, "message": f"unknown path {path}"}, None

    def _create_task(self, data: dict[str, Any]) -> dict[str, Any]:
        token = data.get("token", "")
        task_token = f"fake-task-{uuid.uuid4().hex[:12]}"
        self.jobs[task_token] = Job(task_token=task_token, session_token=token)
        self._status_polls[task_token] = 0
        if self._catalog is not None:
            return self._catalog.create_task_body(task_token)
        return {
            "error": 0,
            "message": "OK",
            "task_token": task_token,
            "upload_url": f"https://fake.qencode.test/upload/{task_token}",
        }

    def _start_encode2(self, data: dict[str, Any]) -> dict[str, Any]:
        task_token = data.get("task_token", "")
        job = self.jobs.get(task_token)
        if not job:
            return {"error": 13, "message": "task_token did not pass validation."}

        raw_query = data.get("query", "{}")
        try:
            parsed = json.loads(raw_query)
        except json.JSONDecodeError:
            return {"error": 14, "message": "query is not valid JSON"}

        job.query = parsed.get("query") if isinstance(parsed.get("query"), dict) else parsed
        job.payload = data.get("payload")
        job.status = JobStatus.PROCESSING
        job.percent = 0

        if self._catalog is not None:
            return self._catalog.start_encode2_body(task_token)
        return {
            "error": 0,
            "message": "OK",
            "status_url": f"https://fake.qencode.test/status/{task_token}",
        }

    def _status(self, data: dict[str, Any]) -> dict[str, Any]:
        raw = data.get("task_tokens", "")
        tokens = [t.strip() for t in str(raw).split(",") if t.strip()]
        if not tokens:
            return {
                "error": 0,
                "statuses": {
                    str(raw): {
                        "status": "error",
                        "error": 13,
                        "error_description": "unknown task_token",
                    }
                },
            }
        if self._catalog is not None and len(tokens) == 1:
            job = self.jobs.get(tokens[0])
            if not job:
                return self._catalog.unknown_status_body()
            self._advance_job(job)
            return self._catalog.status_body(job)
        return {
            "error": 0,
            "statuses": {token: self._status_one(token) for token in tokens},
        }

    def _advance_job(self, job: Job) -> None:
        if job.status in TERMINAL_STATUSES:
            return
        polls = self._status_polls.get(job.task_token, 0) + 1
        self._status_polls[job.task_token] = polls
        if polls >= self.auto_complete_after_polls:
            job.status = JobStatus.COMPLETED
            job.percent = 100
            self._seed_completed_artifacts(job)
        else:
            job.status = JobStatus.PROCESSING
            job.percent = min(90, polls * 40)

    def _status_one(self, task_token: str) -> dict[str, Any]:
        job = self.jobs.get(task_token)
        if not job:
            return {
                "status": "error",
                "error": 13,
                "error_description": "unknown task_token",
            }
        self._advance_job(job)
        status_obj: dict[str, Any] = {
            "status": job.status.value,
            "percent": job.percent,
            "error": job.error,
            "error_description": job.error_description,
            "videos": job.videos,
            "warnings": [],
            "images": [],
            "audios": [],
            "texts": job.texts,
            "api_version": "v1",
            "status_url": f"https://fake.qencode.test/status/{task_token}",
        }
        if job.status == JobStatus.COMPLETED:
            # Numeric-valued fields the upstream serialises as STRINGS.
            status_obj["duration"] = "5.759"
            status_obj["source_size"] = "2.71626"
        return status_obj

    def _detailed_status(self, task_token: str) -> dict[str, Any]:
        """Master-``status_url`` response: current job state with richer videos.

        Mirrors the ``{statuses: {token: ...}}`` envelope of ``/v1/status``
        but does NOT advance the auto-complete poll counter (it's a read of
        whatever state the compact ``/v1/status`` call already produced) and
        enriches each output video with the per-rendition detail the master
        node carries (bitrate / size / storage) so a test can prove the
        detailed hop actually happened.
        """
        job = self.jobs.get(task_token)
        if not job:
            return {
                "error": 0,
                "statuses": {
                    task_token: {
                        "status": "error",
                        "error": 13,
                        "error_description": "unknown task_token",
                    }
                },
            }

        enriched = [
            {**v, "bitrate": 793, "size": "0.58", "storage": {"host": "fake.qencode.test"}}
            for v in (job.videos or [])
        ]
        status_obj: dict[str, Any] = {
            "status": job.status.value,
            "percent": job.percent,
            "error": job.error,
            "error_description": job.error_description,
            "videos": enriched,
            "warnings": [],
            "images": [],
            "audios": [],
            "texts": job.texts,
            "api_version": "v1",
            "status_url": f"https://fake.qencode.test/status/{task_token}",
        }
        if job.status == JobStatus.COMPLETED:
            status_obj["duration"] = "5.759"
            status_obj["source_size"] = "2.71626"
        return {"error": 0, "statuses": {task_token: status_obj}}

    def _seed_completed_artifacts(self, job: Job) -> None:
        """Fill in the artifacts a job that just auto-completed carries.

        An analysis output (``video_intelligence``, ``ai_detection``,
        ``speech_to_text``, ``metadata``, ``vmaf``) returns its answer as a FILE
        listed in ``texts[]`` and produces no video at all. Handing such a job
        an .mp4 with an empty ``texts[]`` is a state the real API cannot reach,
        and an agent that sees it reasonably concludes the analysis never ran —
        which turned into a false L4 failure rather than a real finding.
        """
        artifacts = _analysis_artifacts(job.query)
        if not artifacts:
            if self._catalog is None:
                job.videos = [{"url": f"https://fake.qencode.test/out/{job.task_token}.mp4"}]
            return
        if job.texts:  # a test / eval case seeded its own file — leave it alone
            return
        for output, name, body in artifacts:
            self.add_text_output(job.task_token, kind=output, name=name, content=body)

    def _require_job(self, task_token: str) -> Job:
        job = self.jobs.get(task_token)
        if not job:
            raise KeyError(f"unknown task_token: {task_token}")
        return job
