"""Map eval-case ``fake_setup`` YAML blocks onto :class:`FakeQencode`."""

from __future__ import annotations

from typing import Any

from tests.unit._fakes.qencode import FakeQencode, JobStatus
from tests.unit._fakes.storage import FakeStorage

_STATUS_MAP: dict[str, JobStatus] = {
    "queued": JobStatus.QUEUED,
    "processing": JobStatus.PROCESSING,
    "completed": JobStatus.COMPLETED,
    "error": JobStatus.ERROR,
    "failed": JobStatus.FAILED,
}


def apply_fake_setup(fake: FakeQencode, setup: dict[str, Any] | None) -> None:
    """Pre-seed jobs and tune poll behaviour before an eval case runs."""
    if not setup:
        return

    if polls := setup.get("auto_complete_after_polls"):
        fake.auto_complete_after_polls = max(1, int(polls))

    for job_spec in setup.get("jobs") or []:
        raw_status = str(job_spec.get("status", "queued")).lower()
        status = _STATUS_MAP.get(raw_status, JobStatus.QUEUED)
        task_token = str(job_spec["task_token"])
        fake.register_job(
            task_token=task_token,
            session_token=str(job_spec.get("session_token", "eval-session")),
            status=status,
            percent=int(job_spec.get("percent", 0)),
            error=int(job_spec.get("error", 0)),
            error_description=job_spec.get("error_description"),
        )
        _apply_text_outputs(fake, task_token, job_spec.get("texts"))


def _apply_text_outputs(
    fake: FakeQencode,
    task_token: str,
    specs: list[dict[str, Any]] | None,
) -> None:
    """Attach analysis / transcript result files to a seeded job (QCD-4560).

    Each spec becomes a ``texts[]`` pointer in the job status PLUS a real file
    the fake serves over https, so a case can require the agent to build the
    file URL and read it with ``fetch_job_result``::

        texts:
          - kind: video_intelligence   # folder segment in the URL
            name: categorization.json  # storage.names.<ext>
            meta: {categories: null}   # omit for the all-null default
            content: '{"categories": [...]}'
    """
    for spec in specs or []:
        fake.add_text_output(
            task_token,
            kind=str(spec.get("kind", "video_intelligence")),
            name=str(spec.get("name", "result.json")),
            content=str(spec.get("content", "")),
            meta=spec.get("meta"),
        )


def apply_storage_setup(storage: FakeStorage, setup: dict[str, Any] | None) -> None:
    """Pre-seed buckets / objects / queued errors from a case ``fake_setup.storage``.

    Shape (all keys optional)::

        storage:
          buckets:
            - name: assets
              region: us-west   # default us-west
              public: false     # default false
          objects:
            - bucket: assets
              key: raw/clip.mp4
              size: 2048        # default 1024
              content: '{"result": []}'   # optional: served verbatim on the
                                          # presigned GET (size then follows
                                          # from it) so fetch_job_result can
                                          # read a real body back
          errors:
            - op: create_bucket
              code: bucket_conflict
              detail: "name already taken by another account"
              http_status: 409  # default 400
    """
    if not setup:
        return
    block = setup.get("storage")
    if not isinstance(block, dict):
        return

    for spec in block.get("buckets") or []:
        storage.add_bucket(
            str(spec["name"]),
            region=str(spec.get("region", "us-west")),
            public=bool(spec.get("public", False)),
        )

    for spec in block.get("objects") or []:
        content = spec.get("content")
        storage.add_object(
            str(spec["bucket"]),
            str(spec["key"]),
            size=int(spec.get("size", 1024)),
            content=None if content is None else str(content),
        )

    for spec in block.get("errors") or []:
        storage.queue_error(
            str(spec["op"]),
            code=str(spec.get("code", "storage_error")),
            detail=str(spec.get("detail", "storage error")),
            http_status=int(spec.get("http_status", 400)),
        )
