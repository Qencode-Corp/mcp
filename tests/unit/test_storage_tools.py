"""L2: Media Storage MCP tools (QCD-4422)."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from qencode_mcp.config import config
from qencode_mcp.server import (
    create_bucket,
    download_url_to_bucket,
    get_download_url,
    list_buckets,
    list_objects,
)
from qencode_mcp.server.tool_output_schemas import TOOL_OUTPUT_SCHEMAS
from qencode_mcp.storage import SourceRedirectError, stream_source_to_presigned_put
from tests._support.output_validation import assert_result_matches_output_schema
from tests._support.tool_context import tool_auth_context

pytestmark = pytest.mark.unit

_STORAGE_URL = config.PORTAL_STORAGE_DERIVE_URL


def _portal(handler):
    router = respx.mock(assert_all_called=False)
    router.start()
    router.post(_STORAGE_URL).mock(side_effect=handler)
    return router


@pytest.mark.asyncio
async def test_list_buckets_returns_portal_buckets() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"buckets": [
                {"name": "my-videos", "region": "us-west",
                 "created_at": "2026-06-01T10:00:00Z", "public": True}
            ]},
        )

    router = _portal(handler)
    try:
        async with tool_auth_context():
            result = await list_buckets()
    finally:
        router.stop()

    assert result["buckets"][0]["name"] == "my-videos"
    assert_result_matches_output_schema(
        result, TOOL_OUTPUT_SCHEMAS["list_buckets"], label="list_buckets"
    )


@pytest.mark.asyncio
async def test_create_bucket_rejects_unknown_region() -> None:
    async with tool_auth_context():
        with pytest.raises(ValueError, match="region"):
            await create_bucket("my-bucket", "mars-1")


@pytest.mark.asyncio
async def test_create_bucket_passes_name_and_region() -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content.decode()))
        return httpx.Response(200, json={"bucket": "my-bucket", "region": "us-west",
                                         "status": "created"})

    router = _portal(handler)
    try:
        async with tool_auth_context():
            result = await create_bucket("my-bucket", "us-west")
    finally:
        router.stop()

    assert seen["op"] == "create_bucket"
    assert seen["name"] == "my-bucket"
    assert seen["region"] == "us-west"
    assert result == {"bucket": "my-bucket", "region": "us-west", "status": "created"}
    assert_result_matches_output_schema(
        result, TOOL_OUTPUT_SCHEMAS["create_bucket"], label="create_bucket"
    )


@pytest.mark.asyncio
async def test_list_objects_forwards_prefix_and_returns_next_token() -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content.decode()))
        return httpx.Response(200, json={
            "objects": [{"key": "raw/a.mp4", "size": 10, "last_modified": "2026-06-01T10:00:00Z"}],
            "is_truncated": True,
            "next_token": "tok-2",
        })

    router = _portal(handler)
    try:
        async with tool_auth_context():
            result = await list_objects("my-videos", prefix="raw/")
    finally:
        router.stop()

    assert seen["prefix"] == "raw/"
    assert "continuation_token" not in seen
    assert result["is_truncated"] is True
    assert result["next_token"] == "tok-2"
    assert_result_matches_output_schema(
        result, TOOL_OUTPUT_SCHEMAS["list_objects"], label="list_objects"
    )


@pytest.mark.asyncio
async def test_get_download_url_preserves_signed_url_and_clamps_expires() -> None:
    """The presigned/CDN URL must reach the agent verbatim (no secret redaction)."""
    signed = "https://us-west.s3-qa.qencode.com/my-videos/out.mp4?X-Amz-Signature=deadbeefsig"
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content.decode()))
        return httpx.Response(200, json={"url": signed, "method": "GET",
                                         "expires_at": "2026-06-01T10:10:00Z"})

    router = _portal(handler)
    try:
        async with tool_auth_context():
            result = await get_download_url("my-videos", "out.mp4", expires=9999)
    finally:
        router.stop()

    assert result["url"] == signed
    assert result["method"] == "GET"
    assert seen["expires"] == 600  # clamped to the [300, 600] window
    assert_result_matches_output_schema(
        result, TOOL_OUTPUT_SCHEMAS["get_download_url"], label="get_download_url"
    )


@pytest.mark.asyncio
async def test_download_url_to_bucket_streams_bytes() -> None:
    payload = b"hello-media-bytes"
    put_url = "https://us-west.s3-qa.qencode.com/my-videos/raw/in.mov?X-Amz-Signature=sig"

    router = respx.mock(assert_all_called=True)
    router.start()
    router.post(_STORAGE_URL).mock(
        return_value=httpx.Response(200, json={"url": put_url, "method": "PUT",
                                               "expires_at": "2026-06-01T10:10:00Z"})
    )
    router.get("https://example.com/in.mov").mock(
        return_value=httpx.Response(200, content=payload)
    )
    put_route = router.put(put_url).mock(return_value=httpx.Response(200))
    try:
        async with tool_auth_context():
            result = await download_url_to_bucket(
                "https://example.com/in.mov", "my-videos", "raw/in.mov"
            )
    finally:
        router.stop()

    assert result == {"bucket": "my-videos", "key": "raw/in.mov",
                      "size_bytes": len(payload), "status": "uploaded"}
    assert put_route.calls.last.request.content == payload
    assert_result_matches_output_schema(
        result, TOOL_OUTPUT_SCHEMAS["download_url_to_bucket"], label="download_url_to_bucket"
    )


@pytest.mark.asyncio
async def test_download_url_to_bucket_rejects_ssrf_source() -> None:
    async with tool_auth_context():
        with pytest.raises(ValueError):
            await download_url_to_bucket("https://127.0.0.1/secret", "b", "k")


@pytest.mark.asyncio
async def test_download_url_to_bucket_rejects_non_qencode_presigned_host() -> None:
    """Defense-in-depth: a portal-returned PUT URL off *.qencode.com is refused."""
    router = _portal(
        lambda _r: httpx.Response(200, json={"url": "https://evil.example/put", "method": "PUT",
                                             "expires_at": "2026-06-01T10:10:00Z"})
    )
    try:
        async with tool_auth_context():
            with pytest.raises(ValueError, match="qencode"):
                await download_url_to_bucket("https://example.com/in.mov", "b", "k")
    finally:
        router.stop()


@pytest.mark.asyncio
async def test_download_url_to_bucket_rejects_non_http_scheme() -> None:
    """`s3://` (and other non-http schemes) are refused before any portal call.

    Ingest is an http(s)-only server-side pull; `s3://` sources belong to the
    upstream/portal transcoding flow, not this tool.
    """
    async with tool_auth_context():
        with pytest.raises(ValueError, match="http"):
            await download_url_to_bucket("s3://bucket/key.mov", "b", "k")


@pytest.mark.asyncio
async def test_download_url_to_bucket_errors_when_portal_omits_presigned_url() -> None:
    """A malformed portal response (no `url`) surfaces as a clean RuntimeError."""
    router = _portal(
        lambda _r: httpx.Response(200, json={"method": "PUT",
                                             "expires_at": "2026-06-01T10:10:00Z"})
    )
    try:
        async with tool_auth_context():
            with pytest.raises(RuntimeError, match="presigned upload URL"):
                await download_url_to_bucket("https://example.com/in.mov", "b", "k")
    finally:
        router.stop()


# ---------------------------------------------------------------------------
# stream_source_to_presigned_put — the byte-transfer helper. Tested directly so
# the redirect-SSRF and size-cap guards have coverage independent of the portal.
# ---------------------------------------------------------------------------

_PUT_URL = "https://us-west.s3-qa.qencode.com/b/k?X-Amz-Signature=sig"


@pytest.mark.asyncio
async def test_stream_rejects_source_redirect() -> None:
    """A 3xx on the source GET is refused (redirect-based SSRF), no PUT attempted."""
    router = respx.mock(assert_all_called=False)
    router.start()
    router.get("https://example.com/in.mov").mock(
        return_value=httpx.Response(302, headers={"location": "http://169.254.169.254/"})
    )
    put_route = router.put(_PUT_URL).mock(return_value=httpx.Response(200))
    try:
        with pytest.raises(SourceRedirectError, match="redirect") as exc:
            await stream_source_to_presigned_put("https://example.com/in.mov", _PUT_URL)
        assert exc.value.status_code == 302
        assert exc.value.location == "http://169.254.169.254/"
    finally:
        router.stop()
    assert put_route.call_count == 0


@pytest.mark.asyncio
async def test_stream_enforces_max_transfer_bytes() -> None:
    """A source larger than the cap aborts the transfer with a ValueError."""
    router = respx.mock(assert_all_called=False)
    router.start()
    router.get("https://example.com/big.bin").mock(
        return_value=httpx.Response(200, content=b"x" * 100)
    )
    router.put(_PUT_URL).mock(return_value=httpx.Response(200))
    try:
        with pytest.raises(ValueError, match="max transfer size"):
            await stream_source_to_presigned_put(
                "https://example.com/big.bin", _PUT_URL, max_bytes=10
            )
    finally:
        router.stop()


@pytest.mark.asyncio
async def test_download_url_to_bucket_redirect_returns_location() -> None:
    """A 302 is a successful MCP result with the public Location to retry."""
    put_url = "https://us-west.s3-qa.qencode.com/my-videos/raw/in.mov?X-Amz-Signature=sig"
    final = "https://cdn.example.com/in.mov"
    router = respx.mock(assert_all_called=False)
    router.start()
    router.post(_STORAGE_URL).mock(
        return_value=httpx.Response(
            200, json={"url": put_url, "method": "PUT", "expires_at": "2026-06-01T10:10:00Z"}
        )
    )
    router.get("https://example.com/in.mov").mock(
        return_value=httpx.Response(302, headers={"location": final})
    )
    put_route = router.put(put_url).mock(return_value=httpx.Response(200))
    try:
        async with tool_auth_context():
            result = await download_url_to_bucket(
                "https://example.com/in.mov", "my-videos", "raw/in.mov"
            )
    finally:
        router.stop()

    assert result["status"] == "redirect_not_followed"
    assert result["location"] == final
    assert "final direct URL" in result["error"]
    assert put_route.call_count == 0
    assert_result_matches_output_schema(
        result, TOOL_OUTPUT_SCHEMAS["download_url_to_bucket"],
        label="download_url_to_bucket",
    )


@pytest.mark.asyncio
async def test_download_url_to_bucket_omits_unsafe_redirect_location() -> None:
    """Metadata-IP Location is not echoed (redirect-based SSRF)."""
    put_url = "https://us-west.s3-qa.qencode.com/my-videos/raw/in.mov?X-Amz-Signature=sig"
    router = respx.mock(assert_all_called=False)
    router.start()
    router.post(_STORAGE_URL).mock(
        return_value=httpx.Response(
            200, json={"url": put_url, "method": "PUT", "expires_at": "2026-06-01T10:10:00Z"}
        )
    )
    router.get("https://example.com/in.mov").mock(
        return_value=httpx.Response(302, headers={"location": "http://169.254.169.254/"})
    )
    try:
        async with tool_auth_context():
            result = await download_url_to_bucket(
                "https://example.com/in.mov", "my-videos", "raw/in.mov"
            )
    finally:
        router.stop()

    assert result["status"] == "redirect_not_followed"
    assert "location" not in result
    assert "169.254" not in result["error"]


@pytest.mark.asyncio
async def test_list_buckets_account_suspended_returns_error_dict() -> None:
    router = _portal(
        lambda _r: httpx.Response(
            403,
            json={
                "error": "forbidden",
                "detail": "account suspended",
                "code": "account_suspended",
                "status": 403,
            },
        )
    )
    try:
        async with tool_auth_context():
            result = await list_buckets()
    finally:
        router.stop()

    assert result["buckets"] == []
    assert "suspended" in result["error"].lower()
    assert "portal.qencode.com" in result["error"]
    assert_result_matches_output_schema(
        result, TOOL_OUTPUT_SCHEMAS["list_buckets"], label="list_buckets"
    )
