"""L2: QencodeClient connector regressions (CLAUDE.md / TZ)."""

from __future__ import annotations

import json
import re
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import respx

from qencode_mcp.client import QencodeClient
from qencode_mcp.errors import QencodeAPIError

pytestmark = pytest.mark.unit


@pytest.fixture
def api_base() -> str:
    import os

    return os.environ["QENCODE_API_BASE"].rstrip("/")


@pytest.mark.asyncio
async def test_start_encode2_wraps_bare_query(api_base: str, fake_qencode) -> None:
    with respx.mock(assert_all_called=False) as router:
        fake_qencode.register_respx(router, api_base)
        client = QencodeClient()
        try:
            task = await client.create_task("sess")
            await client.start_encode2(
                "sess",
                task["task_token"],
                {"source": "https://example.com/a.mp4", "format": [{"output": "mp4"}]},
            )
        finally:
            await client.aclose()
    assert "query" in json.loads(fake_qencode.calls[1].data["query"])


@pytest.mark.asyncio
async def test_status_uses_task_tokens_plural(api_base: str, fake_qencode) -> None:
    with respx.mock(assert_all_called=False) as router:
        fake_qencode.register_respx(router, api_base)
        client = QencodeClient()
        try:
            token = fake_qencode.handle("/v1/create_task", {"token": "s"})[1]["task_token"]
            await client.status("s", token)
        finally:
            await client.aclose()
    assert "task_tokens" in fake_qencode.calls[-1].data


@pytest.mark.asyncio
async def test_status_many_joins_tokens(api_base: str, fake_qencode) -> None:
    with respx.mock(assert_all_called=False) as router:
        fake_qencode.register_respx(router, api_base)
        client = QencodeClient()
        try:
            a = fake_qencode.handle("/v1/create_task", {"token": "s"})[1]["task_token"]
            b = fake_qencode.handle("/v1/create_task", {"token": "s"})[1]["task_token"]
            result = await client.status_many("s", [a, b])
        finally:
            await client.aclose()
    assert fake_qencode.calls[-1].data["task_tokens"] == f"{a},{b}"
    assert a in result and b in result


@pytest.mark.asyncio
async def test_status_many_splits_error_21_into_pairs() -> None:
    client = QencodeClient()
    seen: list[str] = []

    async def fake_post(path: str, data: dict) -> dict:
        joined = data["task_tokens"]
        seen.append(joined)
        parts = joined.split(",")
        if len(parts) > 2:
            raise QencodeAPIError(21)
        return {"error": 0, "statuses": {t: {"status": "completed"} for t in parts}}

    client._post = fake_post  # type: ignore[method-assign]
    try:
        result = await client.status_many("s", ["t1", "t2", "t3"])
    finally:
        await client.aclose()
    assert seen[0] == "t1,t2,t3"
    assert "t1,t2" in seen
    assert "t3" in seen
    assert set(result) == {"t1", "t2", "t3"}


@pytest.mark.asyncio
async def test_status_at_url_posts_to_master_and_unwraps(api_base: str, fake_qencode) -> None:
    with respx.mock(assert_all_called=False) as router:
        fake_qencode.register_respx(router, api_base)
        client = QencodeClient()
        try:
            token = fake_qencode.handle("/v1/create_task", {"token": "s"})[1]["task_token"]
            fake_qencode.jobs[token].videos = [{"url": "https://fake.qencode.test/out/x.mp4"}]
            from tests.unit._fakes.qencode import JobStatus

            fake_qencode.set_job_status(token, JobStatus.COMPLETED, percent=100)
            status_url = f"https://fake.qencode.test/status/{token}"
            result = await client.status_at_url("s", status_url, token)
        finally:
            await client.aclose()
    # Posted the plural task_tokens shape to the master URL …
    assert fake_qencode.calls[-1].path == f"/status/{token}"
    assert fake_qencode.calls[-1].data["task_tokens"] == token
    # … and the {statuses: {token: ...}} envelope was unwrapped.
    assert result["status"] == "completed"
    assert result["videos"][0]["bitrate"] == 793


@pytest.mark.asyncio
async def test_retries_once_on_remote_protocol_error(api_base: str) -> None:
    attempts = 0

    def flaky(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.RemoteProtocolError("dropped")
        return httpx.Response(200, json={"error": 0, "task_token": "t"})

    with respx.mock(assert_all_called=False) as router:
        router.post(url=re.compile(rf"^{re.escape(api_base)}/.*")).mock(side_effect=flaky)
        client = QencodeClient()
        try:
            with patch("qencode_mcp.client.asyncio.sleep", new_callable=AsyncMock) as sleep:
                await client.create_task("sess")
            assert attempts == 2
            sleep.assert_awaited_once()
        finally:
            await client.aclose()
