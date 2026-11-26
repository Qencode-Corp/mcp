"""L2: live streaming MCP tools (QCD-4904)."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from qencode_mcp.config import config
from qencode_mcp.errors import LivestreamError
from qencode_mcp.server import (
    add_simulcast_target,
    create_live_stream,
    get_live_stream_key,
    list_live_projects,
    start_live_stream,
    update_live_stream,
)
from qencode_mcp.server.tool_output_schemas import TOOL_OUTPUT_SCHEMAS
from tests._support.output_validation import assert_result_matches_output_schema
from tests._support.tool_context import tool_auth_context

pytestmark = pytest.mark.unit

_URL = config.PORTAL_LIVESTREAM_DERIVE_URL


def _portal(handler):
    router = respx.mock(assert_all_called=False)
    router.start()
    router.post(_URL).mock(side_effect=handler)
    return router


@pytest.mark.asyncio
async def test_list_live_projects_returns_portal_body() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        assert body["op"] == "list_live_projects"
        assert body["user_sub"]
        assert body["project_id"]
        return httpx.Response(
            200,
            json={"live_projects": [{"id": "p1", "name": "Your First Live Project"}]},
        )

    router = _portal(handler)
    try:
        async with tool_auth_context():
            result = await list_live_projects()
    finally:
        router.stop()

    assert result["live_projects"][0]["name"] == "Your First Live Project"
    assert_result_matches_output_schema(
        result, TOOL_OUTPUT_SCHEMAS["list_live_projects"], label="list_live_projects"
    )


@pytest.mark.asyncio
async def test_create_live_stream_returns_ambiguous_projects() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            409,
            json={
                "error": 1,
                "detail": "pick a live project",
                "code": "live_project_ambiguous",
                "live_projects": [{"id": "p1", "name": "A"}],
            },
        )

    router = _portal(handler)
    try:
        async with tool_auth_context():
            result = await create_live_stream()
    finally:
        router.stop()

    assert result["code"] == "live_project_ambiguous"
    assert result["live_projects"] == [{"id": "p1", "name": "A"}]
    assert "pick a live project" in result["error"]


@pytest.mark.asyncio
async def test_get_live_stream_key_returns_only_id_key_and_ingest() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        assert body["op"] == "get_live_stream_key"
        assert body["stream_id"] == "stream-1"
        return httpx.Response(
            200,
            json={
                "stream": {
                    "id": "stream-1",
                    "name": "QA MCP smoke",
                    "status": "live",
                    "stream_key": "obs-key",
                    "playback_ids": [{"id": "play-1", "policy": "public"}],
                    "ingest": {
                        "rtmp": "rtmp://rtmp-live-qa.qencode.com/qlive",
                        "rtmps": "rtmps://rtmp-live-qa.qencode.com/qlive",
                        "host": "live.example.com",
                    },
                    "dvr": {"enabled": False},
                }
            },
        )

    router = _portal(handler)
    try:
        async with tool_auth_context():
            result = await get_live_stream_key("stream-1")
    finally:
        router.stop()

    assert result == {
        "stream": {
            "id": "stream-1",
            "stream_key": "obs-key",
            "ingest": {
                "rtmp": "rtmp://rtmp-live-qa.qencode.com/qlive",
                "rtmps": "rtmps://rtmp-live-qa.qencode.com/qlive",
                "host": "live.example.com",
            },
        }
    }
    assert_result_matches_output_schema(
        result, TOOL_OUTPUT_SCHEMAS["get_live_stream_key"], label="get_live_stream_key"
    )


@pytest.mark.asyncio
async def test_get_live_stream_key_keeps_error_and_odd_shapes() -> None:
    def not_found(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            404,
            json={"error": 1, "detail": "stream 'missing' not found", "code": "stream_not_found"},
        )

    router = _portal(not_found)
    try:
        async with tool_auth_context():
            missing = await get_live_stream_key("missing")
    finally:
        router.stop()

    assert missing["code"] == "stream_not_found"
    assert "not found" in missing["error"]

    def no_key(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"stream": {"id": "stream-1", "name": "untouched", "status": "live"}},
        )

    router = _portal(no_key)
    try:
        async with tool_auth_context():
            untouched = await get_live_stream_key("stream-1")
    finally:
        router.stop()

    assert untouched["stream"]["name"] == "untouched"
    assert "stream_key" not in untouched["stream"]


@pytest.mark.asyncio
async def test_get_live_stream_key_falls_back_when_narrow_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"stream": {"id": "stream-1", "stream_key": "obs-key", "name": "keep-me"}},
        )

    def boom(_result: dict) -> dict:
        raise RuntimeError("trim failed")

    monkeypatch.setattr("qencode_mcp.server.livestream._narrow_live_stream_key", boom)
    router = _portal(handler)
    try:
        async with tool_auth_context():
            result = await get_live_stream_key("stream-1")
    finally:
        router.stop()

    assert result["stream"]["name"] == "keep-me"
    assert result["stream"]["stream_key"] == "obs-key"


@pytest.mark.asyncio
async def test_upstream_5xx_still_raises() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            502,
            json={"error": 1, "detail": "live api down", "code": "live_api_error"},
        )

    router = _portal(handler)
    try:
        async with tool_auth_context():
            with pytest.raises(LivestreamError) as exc:
                await list_live_projects()
    finally:
        router.stop()

    assert exc.value.status == 502
    assert exc.value.code == "live_api_error"


@pytest.mark.asyncio
async def test_live_timeout_is_a_normal_result() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            504,
            json={"error": 1, "detail": "live streaming API timeout", "code": "live_timeout"},
        )

    router = _portal(handler)
    try:
        async with tool_auth_context():
            result = await start_live_stream("stream-1")
    finally:
        router.stop()

    assert result["code"] == "live_timeout"
    assert "timeout" in result["error"]


@pytest.mark.asyncio
async def test_update_with_no_fields_does_not_call_the_portal() -> None:
    router = respx.mock(assert_all_called=False)
    router.start()
    route = router.post(_URL).mock(return_value=httpx.Response(500, json={}))
    try:
        async with tool_auth_context():
            result = await update_live_stream("stream-1")
    finally:
        router.stop()

    assert result["code"] == "nothing_to_update"
    assert route.call_count == 0


@pytest.mark.asyncio
async def test_simulcast_rejects_non_rtmp_url() -> None:
    router = respx.mock(assert_all_called=False)
    router.start()
    route = router.post(_URL).mock(return_value=httpx.Response(500, json={}))
    try:
        async with tool_auth_context():
            result = await add_simulcast_target("stream-1", "https://example.com/live")
    finally:
        router.stop()

    assert result["code"] == "invalid_field"
    assert "rtmp://" in result["error"]
    assert route.call_count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url",
    [
        "rtmp://127.0.0.1/live",
        "rtmps://10.0.0.5:443/app",
        "rtmp://169.254.169.254/live",
        "rtmp://localhost/live",
        "rtmp:///live",
    ],
)
async def test_simulcast_rejects_private_host(url: str) -> None:
    router = respx.mock(assert_all_called=False)
    router.start()
    route = router.post(_URL).mock(return_value=httpx.Response(500, json={}))
    try:
        async with tool_auth_context():
            result = await add_simulcast_target("stream-1", url)
    finally:
        router.stop()

    assert result["code"] == "invalid_field"
    assert route.call_count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url",
    [
        "http://hooks.example.com/cb",
        "ftp://hooks.example.com/cb",
        "https://127.0.0.1/cb",
        "https://169.254.169.254/latest/meta-data",
        "https://localhost/cb",
    ],
)
async def test_update_rejects_unsafe_callback_url(url: str) -> None:
    router = respx.mock(assert_all_called=False)
    router.start()
    route = router.post(_URL).mock(return_value=httpx.Response(500, json={}))
    try:
        async with tool_auth_context():
            result = await update_live_stream("stream-1", callback_url=url)
    finally:
        router.stop()

    assert result["code"] == "invalid_field"
    assert "callback_url" in result["error"]
    assert route.call_count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("url", ["https://hooks.example.com/cb", ""])
async def test_update_forwards_https_or_empty_callback_url(url: str) -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content.decode()))
        return httpx.Response(200, json={"stream": {"id": "stream-1"}})

    router = _portal(handler)
    try:
        async with tool_auth_context():
            await update_live_stream("stream-1", callback_url=url)
    finally:
        router.stop()

    assert seen["op"] == "update_live_stream"
    assert seen["callback_url"] == url
