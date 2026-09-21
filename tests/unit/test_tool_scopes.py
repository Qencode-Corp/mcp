"""L2-I: scope enforced before Qencode API."""

from __future__ import annotations

import pytest

from qencode_mcp.server import (
    fetch_job_result,
    get_job_status,
    list_jobs,
    start_encode2_raw,
    transcode_video,
)
from tests._support.tool_context import tool_auth_context
from tests.unit._fakes.factories import make_transcode_query

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("fn", "kwargs", "scopes"),
    [
        (transcode_video, {"source": "https://x/", "outputs": [{"output": "mp4"}]}, ["read"]),
        (start_encode2_raw, {"query": make_transcode_query()}, ["read"]),
        (get_job_status, {"task_token": "t"}, ["write"]),
        (list_jobs, {"task_tokens": ["t"]}, ["write"]),
        (
            fetch_job_result,
            {"url": "https://fake.qencode.test/results/t/ai_detection/1-0/r.json"},
            ["write"],
        ),
    ],
)
async def test_wrong_scope_raises_before_api(fn, kwargs, scopes, respx_with_fake) -> None:
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=scopes):
        with pytest.raises(RuntimeError, match="required scope missing"):
            await fn(**kwargs)
    assert fake.calls == []
