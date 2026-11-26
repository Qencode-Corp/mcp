"""L2: Media Storage MCP tools (QCD-4422)."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from qencode_mcp.config import config
from qencode_mcp.errors import StorageError
from qencode_mcp.server import (
    create_bucket,
    download_url_to_bucket,
    get_download_url,
    list_buckets,
    list_objects,
)
from qencode_mcp.server.tool_output_schemas import TOOL_OUTPUT_SCHEMAS
from qencode_mcp.server.tools import _object_extension
from qencode_mcp.storage import (
    SourceClientError,
    SourceRedirectError,
    stream_source_to_presigned_put,
)
from tests._support.output_validation import assert_result_matches_output_schema
from tests._support.tool_context import tool_auth_context
from tests.unit._fakes.storage import INGEST_HOST, FakeStorage

pytestmark = pytest.mark.unit

_STORAGE_URL = config.PORTAL_STORAGE_DERIVE_URL


def _portal(handler):
    router = respx.mock(assert_all_called=False)
    router.start()
    router.post(_STORAGE_URL).mock(side_effect=handler)
    return router


def _fake_storage_portal() -> tuple[respx.MockRouter, FakeStorage]:
    fake = FakeStorage()
    router = respx.mock(assert_all_called=False)
    router.start()
    fake.register_respx(router, _STORAGE_URL)
    return router, fake


@pytest.mark.asyncio
async def test_list_buckets_returns_portal_buckets() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"buckets": [
                {"name": "my-videos", "region": "us-west",
                 "created_at": "2026-06-01T10:00:00Z", "public": True,
                 "destination_prefix": "s3://us-west.s3-qa.qencode.com/my-videos",
                 "cdn_origin": "https://my-videos.media-storage.us-west.qencode.com"}
            ]},
        )

    router = _portal(handler)
    try:
        async with tool_auth_context():
            result = await list_buckets()
    finally:
        router.stop()

    assert result["buckets"][0]["name"] == "my-videos"
    assert result["buckets"][0]["destination_prefix"] == (
        "s3://us-west.s3-qa.qencode.com/my-videos"
    )
    assert result["buckets"][0]["cdn_origin"] == (
        "https://my-videos.media-storage.us-west.qencode.com"
    )
    assert_result_matches_output_schema(
        result, TOOL_OUTPUT_SCHEMAS["list_buckets"], label="list_buckets"
    )


@pytest.mark.parametrize(
    ("key", "ext"),
    [
        ("hls/master.m3u8", "m3u8"),
        ("raw/a.mp4", "mp4"),
        ("file.tar.gz", "gz"),
        ("raw/clip", ""),
        (".htaccess", ""),
        ("dir/.hidden.mp4", "mp4"),
        ("", ""),
    ],
)
def test_object_extension(key: str, ext: str) -> None:
    assert _object_extension(key) == ext


@pytest.mark.asyncio
async def test_list_buckets_omits_cdn_origin_when_private() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"buckets": [
                {"name": "priv", "region": "eu-central",
                 "created_at": "2026-06-01T10:00:00Z", "public": False,
                 "destination_prefix": "s3://eu-central.s3-qa.qencode.com/priv"}
            ]},
        )

    router = _portal(handler)
    try:
        async with tool_auth_context():
            result = await list_buckets()
    finally:
        router.stop()

    assert "cdn_origin" not in result["buckets"][0]
    assert result["buckets"][0]["destination_prefix"].endswith("/priv")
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
                                         "status": "created",
                                         "destination_prefix": "s3://us-west.s3-qa.qencode.com/my-bucket"})

    router = _portal(handler)
    try:
        async with tool_auth_context():
            result = await create_bucket("my-bucket", "us-west")
    finally:
        router.stop()

    assert seen["op"] == "create_bucket"
    assert seen["name"] == "my-bucket"
    assert seen["region"] == "us-west"
    assert result == {
        "bucket": "my-bucket",
        "region": "us-west",
        "status": "created",
        "destination_prefix": "s3://us-west.s3-qa.qencode.com/my-bucket",
    }
    assert_result_matches_output_schema(
        result, TOOL_OUTPUT_SCHEMAS["create_bucket"], label="create_bucket"
    )


def _conflict_then_list(buckets: list[dict]) -> object:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        if body.get("op") == "list_buckets":
            return httpx.Response(200, json={"buckets": buckets})
        return httpx.Response(
            409,
            json={
                "error": "conflict",
                "detail": "bucket name already in use",
                "code": "bucket_conflict",
                "status": 409,
            },
        )

    return handler


@pytest.mark.asyncio
async def test_create_bucket_own_name_conflict_returns_exists() -> None:
    """Portal 409 on a name this account already has is status exists, not isError."""
    router = _portal(
        _conflict_then_list(
            [
                {
                    "name": "claude-test",
                    "region": "us-west",
                    "created_at": "2026-10-14T07:51:57Z",
                    "public": True,
                    "destination_prefix": "s3://us-west.s3-qa.qencode.com/claude-test",
                    "cdn_origin": "https://claude-test.media-storage.us-west.qencode.com",
                }
            ]
        )
    )
    try:
        async with tool_auth_context():
            result = await create_bucket("claude-test", "us-west")
    finally:
        router.stop()

    assert result["status"] == "exists"
    assert result["bucket"] == "claude-test"
    assert result["destination_prefix"].endswith("/claude-test")
    assert "error" not in result
    assert_result_matches_output_schema(
        result, TOOL_OUTPUT_SCHEMAS["create_bucket"], label="create_bucket"
    )


@pytest.mark.asyncio
async def test_create_bucket_foreign_name_conflict_returns_error_dict() -> None:
    router = _portal(_conflict_then_list([]))
    try:
        async with tool_auth_context():
            result = await create_bucket("vr-mode-123", "us-west")
    finally:
        router.stop()

    assert result["status"] == "bucket_conflict"
    assert result["bucket"] == "vr-mode-123"
    assert "another account" in result["error"]
    assert_result_matches_output_schema(
        result, TOOL_OUTPUT_SCHEMAS["create_bucket"], label="create_bucket"
    )


@pytest.mark.asyncio
async def test_list_objects_forwards_prefix_and_returns_next_token() -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content.decode()))
        return httpx.Response(200, json={
            "objects": [{"key": "raw/a.mp4", "size": 10, "last_modified": "2026-06-01T10:00:00Z",
                         "destination_url": "s3://us-west.s3-qa.qencode.com/my-videos/raw/a.mp4",
                         "cdn_url": "https://my-videos.media-storage.us-west.qencode.com/raw/a.mp4"}],
            "is_truncated": True,
            "next_token": "tok-2",
            "region": "us-west",
            "public": True,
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
    assert result["region"] == "us-west"
    assert result["public"] is True
    obj = result["objects"][0]
    assert obj["extension"] == "mp4"
    assert obj["destination_url"].endswith("/raw/a.mp4")
    assert obj["cdn_url"].endswith("/raw/a.mp4")
    assert_result_matches_output_schema(
        result, TOOL_OUTPUT_SCHEMAS["list_objects"], label="list_objects"
    )


@pytest.mark.asyncio
async def test_list_objects_omits_cdn_url_when_private() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "objects": [{"key": "raw/a.mp4", "size": 10, "last_modified": "2026-06-01T10:00:00Z",
                         "destination_url": "s3://eu-central.s3-qa.qencode.com/priv/raw/a.mp4"}],
            "is_truncated": False,
            "region": "eu-central",
            "public": False,
        })

    router = _portal(handler)
    try:
        async with tool_auth_context():
            result = await list_objects("priv")
    finally:
        router.stop()

    assert result["public"] is False
    assert "cdn_url" not in result["objects"][0]
    assert result["objects"][0]["extension"] == "mp4"
    assert_result_matches_output_schema(
        result, TOOL_OUTPUT_SCHEMAS["list_objects"], label="list_objects"
    )


@pytest.mark.asyncio
async def test_list_buckets_does_not_invent_url_fields() -> None:
    """Portal omitted hosts stay omitted — MCP must not assemble them."""
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"buckets": [
                {"name": "legacy", "region": "us-west",
                 "created_at": "2026-06-01T10:00:00Z", "public": True}
            ]},
        )

    router = _portal(handler)
    try:
        async with tool_auth_context():
            result = await list_buckets()
    finally:
        router.stop()

    entry = result["buckets"][0]
    assert "destination_prefix" not in entry
    assert "cdn_origin" not in entry
    assert_result_matches_output_schema(
        result, TOOL_OUTPUT_SCHEMAS["list_buckets"], label="list_buckets"
    )


@pytest.mark.asyncio
async def test_list_objects_computes_extension_without_inventing_urls() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "objects": [{"key": "hls/master.m3u8", "size": 10,
                         "last_modified": "2026-06-01T10:00:00Z"}],
            "is_truncated": False,
        })

    router = _portal(handler)
    try:
        async with tool_auth_context():
            result = await list_objects("my-videos")
    finally:
        router.stop()

    obj = result["objects"][0]
    assert obj["extension"] == "m3u8"
    assert "destination_url" not in obj
    assert "cdn_url" not in obj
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
        result = await download_url_to_bucket("https://127.0.0.1/secret", "b", "k")
    assert result["status"] == "invalid_source"
    assert result["size_bytes"] == 0
    assert "non-routable" in result["error"]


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
async def test_list_objects_unknown_bucket_returns_error_dict() -> None:
    router = _portal(
        lambda _r: httpx.Response(
            404,
            json={
                "error": "not_found",
                "detail": "bucket 'few-files-in-bucket' not found",
                "code": "bucket_not_found",
                "status": 404,
            },
        )
    )
    try:
        async with tool_auth_context():
            result = await list_objects("few-files-in-bucket", prefix="big_buck_bunny1/")
    finally:
        router.stop()
    assert result["objects"] == []
    assert result["is_truncated"] is False
    assert "list_buckets" in result["error"]
    assert "few-files-in-bucket" in result["error"]
    assert_result_matches_output_schema(
        result, TOOL_OUTPUT_SCHEMAS["list_objects"], label="list_objects"
    )


@pytest.mark.asyncio
async def test_download_url_to_bucket_rejects_non_http_scheme() -> None:
    """`s3://` (and other non-http schemes) return a result, not isError.

    Ingest is an http(s)-only server-side pull; `s3://` sources belong to the
    upstream/portal transcoding flow, not this tool.
    """
    async with tool_auth_context():
        result = await download_url_to_bucket("s3://bucket/key.mov", "b", "k")
    assert result["status"] == "invalid_source"
    assert "https" in result["error"]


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


@pytest.mark.asyncio
async def test_download_url_to_bucket_unknown_bucket_returns_error_dict() -> None:
    """`bucket_not_found` is agent-recoverable: dict, not isError."""
    router = _portal(
        lambda _r: httpx.Response(
            404,
            json={
                "error": "not_found",
                "detail": "bucket 'claude-test' not found",
                "code": "bucket_not_found",
                "status": 404,
            },
        )
    )
    try:
        async with tool_auth_context():
            result = await download_url_to_bucket(
                "https://example.com/in.mov", "claude-test", "clip.mp4"
            )
    finally:
        router.stop()

    assert result["status"] == "bucket_not_found"
    assert result["bucket"] == "claude-test"
    assert result["key"] == "clip.mp4"
    assert result["size_bytes"] == 0
    assert "list_buckets" in result["error"]
    assert "claude-test" in result["error"]
    assert_result_matches_output_schema(
        result, TOOL_OUTPUT_SCHEMAS["download_url_to_bucket"],
        label="download_url_to_bucket",
    )


@pytest.mark.asyncio
async def test_download_url_to_bucket_other_storage_errors_still_raise() -> None:
    router = _portal(
        lambda _r: httpx.Response(
            503,
            json={
                "error": "unavailable",
                "detail": "storage not provisioned",
                "code": "storage_not_ready",
                "status": 503,
            },
        )
    )
    try:
        async with tool_auth_context():
            with pytest.raises(StorageError, match="storage_not_ready"):
                await download_url_to_bucket(
                    "https://example.com/in.mov", "my-videos", "clip.mp4"
                )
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
async def test_stream_source_4xx_is_a_client_error_and_skips_put() -> None:
    router = respx.mock(assert_all_called=False)
    router.start()
    router.get("https://example.com/missing.mp4").mock(return_value=httpx.Response(404))
    put_route = router.put(_PUT_URL).mock(return_value=httpx.Response(200))
    try:
        with pytest.raises(SourceClientError, match="HTTP 404") as exc:
            await stream_source_to_presigned_put("https://example.com/missing.mp4", _PUT_URL)
        assert exc.value.status_code == 404
    finally:
        router.stop()
    assert put_route.call_count == 0


@pytest.mark.asyncio
async def test_stream_source_5xx_still_raises() -> None:
    router = respx.mock(assert_all_called=False)
    router.start()
    router.get("https://example.com/down.mp4").mock(return_value=httpx.Response(503))
    router.put(_PUT_URL).mock(return_value=httpx.Response(200))
    try:
        with pytest.raises(httpx.HTTPStatusError):
            await stream_source_to_presigned_put("https://example.com/down.mp4", _PUT_URL)
    finally:
        router.stop()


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
async def test_download_url_to_bucket_source_404_returns_error_dict() -> None:
    """A missing source file is a normal result. The upload is not attempted."""
    put_url = "https://us-west.s3-qa.qencode.com/my-videos/raw/in.mov?X-Amz-Signature=sig"
    router = respx.mock(assert_all_called=False)
    router.start()
    router.post(_STORAGE_URL).mock(
        return_value=httpx.Response(
            200, json={"url": put_url, "method": "PUT", "expires_at": "2026-06-01T10:10:00Z"}
        )
    )
    router.get("https://www.pexels.com/download/video/1/").mock(
        return_value=httpx.Response(404)
    )
    put_route = router.put(put_url).mock(return_value=httpx.Response(200))
    try:
        async with tool_auth_context():
            result = await download_url_to_bucket(
                "https://www.pexels.com/download/video/1/", "my-videos", "raw/in.mov"
            )
    finally:
        router.stop()

    assert result["status"] == "source_unavailable"
    assert result["size_bytes"] == 0
    assert "HTTP 404" in result["error"]
    assert put_route.call_count == 0
    assert_result_matches_output_schema(
        result, TOOL_OUTPUT_SCHEMAS["download_url_to_bucket"],
        label="download_url_to_bucket",
    )


@pytest.mark.asyncio
async def test_download_url_to_bucket_put_500_still_raises() -> None:
    put_url = "https://us-west.s3-qa.qencode.com/my-videos/raw/in.mov?X-Amz-Signature=sig"
    router = respx.mock(assert_all_called=False)
    router.start()
    router.post(_STORAGE_URL).mock(
        return_value=httpx.Response(
            200, json={"url": put_url, "method": "PUT", "expires_at": "2026-06-01T10:10:00Z"}
        )
    )
    router.get("https://example.com/in.mov").mock(
        return_value=httpx.Response(200, content=b"video")
    )
    router.put(put_url).mock(return_value=httpx.Response(500))
    try:
        async with tool_auth_context():
            with pytest.raises(httpx.HTTPStatusError):
                await download_url_to_bucket(
                    "https://example.com/in.mov", "my-videos", "raw/in.mov"
                )
    finally:
        router.stop()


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


@pytest.mark.asyncio
async def test_get_download_url_unknown_bucket_returns_error_dict() -> None:
    router, fake = _fake_storage_portal()
    try:
        async with tool_auth_context():
            result = await get_download_url("missing-bucket", "out.mp4")
    finally:
        router.stop()

    assert result["url"] == ""
    assert result["method"] == "GET"
    assert "list_buckets" in result["error"]
    assert "missing-bucket" in result["error"]
    assert fake.calls[0].op == "exists"
    assert_result_matches_output_schema(
        result, TOOL_OUTPUT_SCHEMAS["get_download_url"], label="get_download_url"
    )


@pytest.mark.asyncio
async def test_get_download_url_missing_key_returns_error_dict() -> None:
    router, fake = _fake_storage_portal()
    fake.add_bucket("my-videos")
    try:
        async with tool_auth_context():
            result = await get_download_url("my-videos", "no-such.mp4")
    finally:
        router.stop()

    assert result["url"] == ""
    assert "no-such.mp4" in result["error"]
    assert "list_objects" in result["error"]
    assert_result_matches_output_schema(
        result, TOOL_OUTPUT_SCHEMAS["get_download_url"], label="get_download_url"
    )


@pytest.mark.asyncio
async def test_download_url_to_bucket_refuses_overwrite() -> None:
    router, fake = _fake_storage_portal()
    fake.add_bucket("my-videos")
    fake.add_object("my-videos", "raw/in.mov")
    try:
        async with tool_auth_context():
            result = await download_url_to_bucket(
                f"https://{INGEST_HOST}/in.mov", "my-videos", "raw/in.mov"
            )
    finally:
        router.stop()

    assert result["status"] == "object_exists"
    assert result["size_bytes"] == 0
    assert "does not overwrite" in result["error"]
    assert [c.op for c in fake.calls] == ["exists"]
    assert_result_matches_output_schema(
        result, TOOL_OUTPUT_SCHEMAS["download_url_to_bucket"],
        label="download_url_to_bucket",
    )


@pytest.mark.asyncio
async def test_download_url_to_bucket_uploads_when_key_is_free() -> None:
    router, fake = _fake_storage_portal()
    fake.add_bucket("my-videos")
    try:
        async with tool_auth_context():
            result = await download_url_to_bucket(
                f"https://{INGEST_HOST}/in.mov", "my-videos", "raw/in.mov"
            )
    finally:
        router.stop()

    assert result["status"] == "uploaded"
    assert result["size_bytes"] > 0
    assert [c.op for c in fake.calls] == ["exists", "put_object"]
    assert_result_matches_output_schema(
        result, TOOL_OUTPUT_SCHEMAS["download_url_to_bucket"],
        label="download_url_to_bucket",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [408, 425, 429])
async def test_stream_source_busy_4xx_still_raises(status_code: int) -> None:
    """408/425/429 mean "try later", not "wrong URL": they stay errors."""
    router = respx.mock(assert_all_called=False)
    router.start()
    router.get("https://example.com/busy.mp4").mock(return_value=httpx.Response(status_code))
    put_route = router.put(_PUT_URL).mock(return_value=httpx.Response(200))
    try:
        with pytest.raises(httpx.HTTPStatusError):
            await stream_source_to_presigned_put("https://example.com/busy.mp4", _PUT_URL)
    finally:
        router.stop()
    assert put_route.call_count == 0
