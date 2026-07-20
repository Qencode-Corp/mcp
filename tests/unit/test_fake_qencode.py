"""L2: self-tests for the stateful Qencode fake (TZ: 'fake … with its own tests')."""

from __future__ import annotations

import pytest

from tests.unit._fakes.qencode import FakeQencode, JobStatus

pytestmark = pytest.mark.unit


def test_create_then_start_records_calls_and_assigns_token() -> None:
    fake = FakeQencode()
    status, body, _ = fake.handle("/v1/create_task", {"token": "s"})
    assert status == 200 and body["error"] == 0 and body["task_token"].startswith("fake-task-")
    token = body["task_token"]
    fake.handle("/v1/start_encode2", {"task_token": token, "query": '{"source":"x","format":[]}'})
    assert [c.path for c in fake.calls] == ["/v1/create_task", "/v1/start_encode2"]
    assert fake.jobs[token].status == JobStatus.PROCESSING


def test_status_walks_to_completed_after_configured_polls() -> None:
    fake = FakeQencode(auto_complete_after_polls=2)
    token = fake.handle("/v1/create_task", {"token": "s"})[1]["task_token"]
    fake.handle("/v1/start_encode2", {"task_token": token, "query": "{}"})
    first = fake.handle("/v1/status", {"task_tokens": token})[1]["statuses"][token]
    second = fake.handle("/v1/status", {"task_tokens": token})[1]["statuses"][token]
    assert first["status"] == JobStatus.PROCESSING.value
    assert second["status"] == JobStatus.COMPLETED.value
    assert second["percent"] == 100 and second["videos"]


def test_queue_error_pops_after_one_use() -> None:
    fake = FakeQencode()
    fake.queue_error("/v1/create_task", error_code=8, message="busy")
    assert fake.handle("/v1/create_task", {"token": "s"})[1]["error"] == 8
    # Second call falls through to default behaviour.
    assert fake.handle("/v1/create_task", {"token": "s"})[1]["error"] == 0


def test_queue_http_records_pending_response() -> None:
    fake = FakeQencode()
    fake.queue_http(
        "/v1/status", status_code=429, json_body={"msg": "slow"}, headers={"Retry-After": "1"}
    )
    pending = fake._pending_http["/v1/status"]
    assert pending[0].status_code == 429 and pending[0].json_body == {"msg": "slow"}


def test_set_job_status_marks_terminal() -> None:
    fake = FakeQencode()
    token = fake.handle("/v1/create_task", {"token": "s"})[1]["task_token"]
    fake.set_job_status(token, JobStatus.FAILED, error=1, error_description="boom")
    s = fake.handle("/v1/status", {"task_tokens": token})[1]["statuses"][token]
    assert s["status"] == "failed" and s["error"] == 1 and s["error_description"] == "boom"


def test_reset_clears_all_state() -> None:
    fake = FakeQencode()
    fake.handle("/v1/create_task", {"token": "s"})
    fake.queue_error("/v1/create_task", error_code=1)
    fake.queue_http("/v1/status", status_code=500)
    fake.reset()
    assert not fake.jobs and not fake.calls
    assert not fake._pending_errors and not fake._pending_http
