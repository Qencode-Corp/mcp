"""L2: FakeQencode backed by locally captured QA JSON fixtures."""

from __future__ import annotations

import pytest

from tests.unit._fakes.fixture_catalog import default_fixtures_dir
from tests.unit._fakes.qencode import FakeQencode, JobStatus

pytestmark = pytest.mark.unit

_has_qa_fixtures = default_fixtures_dir() is not None


@pytest.mark.skipif(not _has_qa_fixtures, reason="evals/fixtures/qa/manifest.json not present")
def test_from_qa_fixtures_create_task_matches_capture_shape() -> None:
    fake = FakeQencode.from_qa_fixtures()
    _, body, _ = fake.handle("/v1/create_task", {"token": "sess"})
    assert body["error"] == 0
    assert body["upload_url"].startswith("https://")
    assert "task_token" in body
    assert body["task_token"] != "f062e3ad925be2fc3594e561017a3073"


@pytest.mark.skipif(not _has_qa_fixtures, reason="evals/fixtures/qa/manifest.json not present")
def test_unknown_task_token_returns_top_level_status_url_only() -> None:
    fake = FakeQencode.from_qa_fixtures()
    _, body, _ = fake.handle("/v1/status", {"task_tokens": "no-such-job"})
    assert set(body.keys()) == {"status_url"}
    assert body["status_url"].startswith("https://")


@pytest.mark.skipif(not _has_qa_fixtures, reason="evals/fixtures/qa/manifest.json not present")
def test_completed_status_has_qa_wire_types() -> None:
    fake = FakeQencode.from_qa_fixtures(auto_complete_after_polls=1)
    token = fake.handle("/v1/create_task", {"token": "s"})[1]["task_token"]
    fake.handle("/v1/start_encode2", {"task_token": token, "query": "{}"})
    inner = fake.handle("/v1/status", {"task_tokens": token})[1]["statuses"][token]
    assert inner["status"] == "completed"
    assert isinstance(inner["percent"], int)
    assert isinstance(inner["duration"], str)
    assert isinstance(inner["source_size"], str)
    assert inner["videos"] and inner["videos"][0].get("storage")


@pytest.mark.skipif(not _has_qa_fixtures, reason="evals/fixtures/qa/manifest.json not present")
def test_register_job_seeds_eval_token_without_create_task() -> None:
    fake = FakeQencode.from_qa_fixtures()
    fake.register_job("eval-abc123", "sess", JobStatus.COMPLETED, percent=100)
    inner = fake.handle("/v1/status", {"task_tokens": "eval-abc123"})[1]["statuses"]["eval-abc123"]
    assert inner["status"] == "completed"
    assert "eval-abc123" in inner["videos"][0]["url"]
