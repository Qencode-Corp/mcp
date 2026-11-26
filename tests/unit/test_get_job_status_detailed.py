"""L2: get_job_status_detailed — two-hop master-status read.

``get_job_status_detailed`` first queries the compact ``/v1/status`` to
learn the per-job master ``status_url``, then follows that URL for the
authoritative detail (per-rendition output URLs, bitrate, size). This
file pins:

* the happy path — both hops happen and the enriched detail is returned;
* the no-``status_url`` fallback — an unknown/queued job has no master
  URL, so the tool returns the compact status WITHOUT a second hop
  instead of raising;
* the SSRF fallback — a master ``status_url`` pointing at loopback /
  private space is NOT followed; the compact status is returned instead.
"""

from __future__ import annotations

import pytest
from jsonschema import Draft202012Validator

from qencode_mcp.server import get_job_status_detailed
from qencode_mcp.server.tool_output_schemas import TOOL_OUTPUT_SCHEMAS
from tests._support.tool_context import tool_auth_context
from tests.unit._fakes.qencode import JobStatus

pytestmark = pytest.mark.unit

_SESSION = "fake-qencode-session-token"


@pytest.mark.asyncio
async def test_follows_master_status_url_for_detail(respx_with_fake) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context():
        token = fake.handle("/v1/create_task", {"token": _SESSION})[1]["task_token"]
        fake.jobs[token].videos = [{"url": "https://fake.qencode.test/out/x.mp4"}]
        fake.set_job_status(token, JobStatus.COMPLETED, percent=100)
        fake.calls.clear()
        result = await get_job_status_detailed(token)

    assert result["status"] == "completed", result
    # The enriched fields only exist on the master (detailed) response —
    # their presence proves the second hop actually fired.
    assert result["videos"][0]["bitrate"] == 793, result
    assert result["videos"][0]["size"] == "0.58", result

    paths = [c.path for c in fake.calls]
    assert "/v1/status" in paths, paths
    assert any(p.startswith("/status/") for p in paths), paths

    Draft202012Validator(TOOL_OUTPUT_SCHEMAS["get_job_status_detailed"]).validate(result)


@pytest.mark.asyncio
async def test_no_status_url_falls_back_to_compact_status(respx_with_fake) -> None:
    """Unknown token → compact status has no ``status_url`` → no second hop,
    and the tool returns the same error shape ``get_job_status`` would."""
    _, fake = respx_with_fake
    async with tool_auth_context():
        result = await get_job_status_detailed("totally-unknown-token")

    assert result.get("error") == 13, result
    paths = [c.path for c in fake.calls]
    assert not any(p.startswith("/status/") for p in paths), paths


@pytest.mark.asyncio
async def test_master_error_status_is_passed_through(respx_with_fake) -> None:
    """A terminal *error* job still resolves the master hop and surfaces the error.

    Pins that ``get_job_status_detailed`` does not swallow or mask an error
    verdict coming back from the master ``status_url`` — the agent must see
    ``status='error'`` + the numeric ``error`` code.
    """
    _, fake = respx_with_fake
    async with tool_auth_context():
        token = fake.handle("/v1/create_task", {"token": _SESSION})[1]["task_token"]
        fake.set_job_status(
            token, JobStatus.ERROR, percent=0, error=8, error_description="upstream boom"
        )
        fake.calls.clear()
        result = await get_job_status_detailed(token)

    assert result["status"] == "error", result
    assert result["error"] == 8, result
    paths = [c.path for c in fake.calls]
    assert "/v1/status" in paths, paths
    assert any(p.startswith("/status/") for p in paths), paths

    Draft202012Validator(TOOL_OUTPUT_SCHEMAS["get_job_status_detailed"]).validate(result)


@pytest.mark.asyncio
async def test_loopback_status_url_is_not_followed(respx_with_fake) -> None:
    """A master ``status_url`` on loopback fails the SSRF host check; the
    tool returns the compact status instead of POSTing to an internal IP."""
    _, fake = respx_with_fake
    token = "ssrf-token"
    fake.queue_http(
        "/v1/status",
        json_body={
            "error": 0,
            "statuses": {
                token: {
                    "status": "processing",
                    "percent": 50,
                    "error": 0,
                    "status_url": "https://127.0.0.1/status/ssrf-token",
                }
            },
        },
    )
    async with tool_auth_context():
        result = await get_job_status_detailed(token)

    assert result["status"] == "processing", result
    paths = [c.path for c in fake.calls]
    assert not any(p.startswith("/status/") for p in paths), paths


@pytest.mark.asyncio
async def test_completed_with_error_flag_reports_error(respx_with_fake) -> None:
    """``status: "completed"`` + ``error: 1`` is a failed job, same as ``get_job_status``."""
    _, fake = respx_with_fake
    async with tool_auth_context():
        token = fake.handle("/v1/create_task", {"token": _SESSION})[1]["task_token"]
        fake.set_job_status(
            token,
            JobStatus.COMPLETED,
            percent=100,
            error=1,
            error_description="source returned 404",
        )
        result = await get_job_status_detailed(token)

    assert result["status"] == "error", result
    assert result["upstream_status"] == "completed", result
    assert result["error"] == 1, result
    assert "source returned 404" in result["error_description"], result
    Draft202012Validator(TOOL_OUTPUT_SCHEMAS["get_job_status_detailed"]).validate(result)
