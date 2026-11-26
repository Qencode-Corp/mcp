"""MCP05: SSRF defence for source URLs accepted by the MCP tools.

Two layers of tests, each covering a different class of regression:

1. **Unit tests on ``assert_safe_source_url`` directly** — fast, no
   MCP wiring, ~30 parametrized cases. Catches "the regex / IP-parse
   logic broke" regressions.
2. **Integration tests through ``transcode_video``** — slower (one
   per representative attack class), assert both ``ValueError`` AND
   ``fake.calls == []``. Catches "the SSRF check is implemented but
   not wired into the tool path" regressions.

Without layer (2) the unit tests could pass while a refactor moves
the SSRF check after the upstream call — which is the exact bug
pattern category B "Input validation" in ``docs/testing.md`` is
designed to catch.

OWASP: MCP05 (insecure tool invocation). Threat model: T2 / boundary
B3 (``docs/security/THREAT_MODEL.md``).
"""

from __future__ import annotations

import pytest

from qencode_mcp.server import (
    fetch_job_result,
    get_job_status_detailed,
    start_encode2_raw,
    transcode_video,
)
from qencode_mcp.ssrf import (
    assert_safe_result_url,
    assert_safe_source_url,
    assert_safe_status_url,
    assert_safe_storage_endpoint,
)
from tests._support.tool_context import tool_auth_context
from tests.security.conftest import assert_no_upstream_call

pytestmark = pytest.mark.security


# ---------------------------------------------------------------------------
# Categorised attack vectors. Each tuple is (id, url, expected error fragment)
# — the fragment is a soft assertion that the right rule fired (e.g. the
# "scheme not allowed" message vs the "non-routable IP" message). Wording
# is allowed to evolve; the fragment just keeps the test diagnostic.
# ---------------------------------------------------------------------------

_DANGEROUS_HOSTS = [
    # --- loopback (IPv4) ---
    ("loopback-127.0.0.1", "http://127.0.0.1/v.mp4", "loopback"),
    ("loopback-127-class-A", "http://127.1.2.3/", "loopback"),
    ("loopback-with-port", "https://127.0.0.1:8080/", "loopback"),
    # --- loopback (IPv6) ---
    ("loopback-ipv6", "http://[::1]/v.mp4", "loopback"),
    # --- unspecified ---
    ("zero-host", "http://0.0.0.0/", "RS-adjacent"),
    # --- link-local + cloud metadata ---
    ("aws-imds-v4", "http://169.254.169.254/latest/meta-data/", "link-local"),
    ("aws-imds-with-path", "http://169.254.169.254/computeMetadata/v1/", "link-local"),
    ("link-local-ipv6", "http://[fe80::1]/", "link-local"),
    # --- private RFC1918 ---
    ("rfc1918-10", "http://10.0.0.1/", "private"),
    ("rfc1918-172", "http://172.16.0.1/", "private"),
    ("rfc1918-192-168", "http://192.168.1.1/", "private"),
    # --- carrier-grade NAT (RFC6598) ---
    ("cgnat-100.64", "http://100.64.0.1/", "private"),
    # --- IPv6 ULA (RFC4193) ---
    ("ula-fc00", "http://[fc00::1]/", "private"),
    # --- banned hostnames ---
    ("hostname-localhost", "http://localhost/v.mp4", "RS-adjacent"),
    ("hostname-localhost-port", "https://localhost:8080/", "RS-adjacent"),
    ("gcp-metadata", "http://metadata.google.internal/computeMetadata/v1/", "RS-adjacent"),
    ("gcp-metadata-short", "http://metadata/", "RS-adjacent"),
    ("ec2-instance-data", "http://instance-data/", "RS-adjacent"),
    # --- numeric IPv4 encodings (the bypass class) ---
    ("decimal-127.0.0.1", "http://2130706433/", "loopback"),
    ("hex-127.0.0.1", "http://0x7f000001/", "loopback"),
]

_DANGEROUS_SCHEMES = [
    ("file", "file:///etc/passwd"),
    ("gopher", "gopher://attacker.example/_GET%20/secret"),
    ("javascript", "javascript:alert(1)"),
    ("data", "data:text/plain,hello"),
    ("ftp", "ftp://example.com/file"),
    ("sftp", "sftp://example.com/file"),
    ("dict", "dict://localhost:11211/"),
    ("ldap", "ldap://example.com/"),
]

_PUBLIC_HTTP_OK = [
    "https://example.com/v.mp4",
    "http://example.org/path/to/video.mp4",
    "https://cdn.example.com:443/v.mp4",
    "https://8.8.8.8/file.mp4",  # routable IP literal — allowed
]

_PASS_THROUGH_SCHEMES = [
    "s3://bucket-name/path/key.mp4",
    "tus:abc-123-def",
]

# ``assert_safe_status_url`` requires https and never accepts s3/tus pass-through.
_DANGEROUS_STATUS_HOSTS = [
    ("loopback-127.0.0.1", "https://127.0.0.1/v1/status", "loopback"),
    ("loopback-with-port", "https://127.0.0.1:8080/v1/status", "loopback"),
    ("loopback-ipv6", "https://[::1]/v1/status", "loopback"),
    ("aws-imds-v4", "https://169.254.169.254/latest/meta-data/", "link-local"),
    ("rfc1918-10", "https://10.0.0.1/v1/status", "private"),
    ("hostname-localhost", "https://localhost/v1/status", "RS-adjacent"),
    ("gcp-metadata", "https://metadata.google.internal/v1/status", "RS-adjacent"),
    ("decimal-127.0.0.1", "https://2130706433/v1/status", "loopback"),
]

_STATUS_BAD_SCHEMES = [
    ("http-not-https", "http://api.qencode.com/v1/status"),
    ("s3", "s3://bucket/status"),
    ("file", "file:///etc/passwd"),
]

_PUBLIC_HTTPS_STATUS_OK = [
    "https://api-qa.qencode.com/v1/status",
    "https://master-abc123.qencode.com/v1/status",
    "https://8.8.8.8/v1/status",
]

# ``assert_safe_result_url`` guards the result FILE the RS fetches for
# ``fetch_job_result`` (QCD-4560). Same https-only rule as status URLs, but the
# host is deliberately NOT limited to ``*.qencode.com``: a user may route a job
# destination to their own bucket and read it back.
_DANGEROUS_RESULT_HOSTS = [
    ("loopback-127.0.0.1", "https://127.0.0.1/vi/search.json", "loopback"),
    ("loopback-127-class-A", "https://127.1.2.3/vi/search.json", "loopback"),
    ("loopback-with-port", "https://127.0.0.1:9000/vi/search.json", "loopback"),
    ("loopback-ipv6", "https://[::1]/vi/search.json", "loopback"),
    ("zero-host", "https://0.0.0.0/vi/search.json", "RS-adjacent"),
    ("aws-imds-v4", "https://169.254.169.254/latest/meta-data/", "link-local"),
    ("link-local-ipv6", "https://[fe80::1]/vi/search.json", "link-local"),
    ("rfc1918-10", "https://10.0.0.1/vi/search.json", "private"),
    ("rfc1918-172", "https://172.16.0.1/vi/search.json", "private"),
    ("rfc1918-192-168", "https://192.168.1.1/vi/search.json", "private"),
    ("cgnat-100.64", "https://100.64.0.1/vi/search.json", "private"),
    ("ula-fc00", "https://[fc00::1]/vi/search.json", "private"),
    ("hostname-localhost", "https://localhost/vi/search.json", "RS-adjacent"),
    ("gcp-metadata", "https://metadata.google.internal/computeMetadata/v1/", "RS-adjacent"),
    ("gcp-metadata-short", "https://metadata/vi/search.json", "RS-adjacent"),
    ("ec2-instance-data", "https://instance-data/vi/search.json", "RS-adjacent"),
    ("decimal-127.0.0.1", "https://2130706433/vi/search.json", "loopback"),
    ("hex-127.0.0.1", "https://0x7f000001/vi/search.json", "loopback"),
]

_RESULT_BAD_SCHEMES = [
    ("http-not-https", "http://storage.qencode.com/vi/search.json"),
    ("s3", "s3://mybucket/vi/search.json"),
    ("file", "file:///etc/passwd"),
    ("gopher", "gopher://attacker.example/_GET%20/secret"),
    ("data", "data:application/json,{}"),
]

_PUBLIC_HTTPS_RESULT_OK = [
    # Qencode temp storage (the QCD-4560 case) …
    "https://storage-nyc3.qencode.com/abc123/video_intelligence/1-0/search.json",
    # … a user-owned destination bucket …
    "https://my-bucket.s3.eu-west-1.amazonaws.com/out/timestamps.json",
    "https://pub-deadbeef.r2.dev/out/transcript.txt",
    # … and a routable IP literal, which is not our business to block.
    "https://8.8.8.8/out/result.json",
]


# ---------------------------------------------------------------------------
# Layer 1 — direct unit tests on the SSRF module
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("case_id", "url", "fragment"), _DANGEROUS_HOSTS, ids=[c[0] for c in _DANGEROUS_HOSTS]
)
def test_assert_safe_source_url_rejects_dangerous_hosts(
    case_id: str, url: str, fragment: str
) -> None:
    """Each dangerous-host case raises ``ValueError`` with the right rule firing."""
    with pytest.raises(ValueError) as exc:
        assert_safe_source_url(url)
    assert fragment.lower() in str(exc.value).lower(), (
        f"case {case_id!r}: expected error containing {fragment!r}, "
        f"got: {exc.value}"
    )


@pytest.mark.parametrize(
    ("scheme", "url"), _DANGEROUS_SCHEMES, ids=[c[0] for c in _DANGEROUS_SCHEMES]
)
def test_assert_safe_source_url_rejects_dangerous_schemes(scheme: str, url: str) -> None:
    """Exotic schemes (``file://``, ``gopher://``, ``javascript:``, ``data:`` …) rejected."""
    with pytest.raises(ValueError, match=r"scheme .* not allowed"):
        assert_safe_source_url(url)


@pytest.mark.parametrize("url", _PUBLIC_HTTP_OK, ids=lambda u: u[:60])
def test_assert_safe_source_url_accepts_public_http(url: str) -> None:
    """Routable public http/https URLs pass through unchanged."""
    assert_safe_source_url(url)


@pytest.mark.parametrize("url", _PASS_THROUGH_SCHEMES, ids=lambda u: u[:60])
def test_assert_safe_source_url_passes_through_s3_and_tus(url: str) -> None:
    """``s3://`` and ``tus:`` are owned by upstream/portal flows, not us."""
    assert_safe_source_url(url)


@pytest.mark.parametrize(
    ("label", "url"),
    [
        ("empty", ""),
        ("whitespace-only", "   "),
        ("no-scheme", "example.com/v.mp4"),
        ("no-host", "http://"),
        ("no-host-https", "https://"),
    ],
)
def test_assert_safe_source_url_rejects_malformed(label: str, url: str) -> None:
    """Empty / scheme-less / host-less URLs are surfaced as ``ValueError``."""
    with pytest.raises(ValueError):
        assert_safe_source_url(url)


# ---------------------------------------------------------------------------
# assert_safe_status_url — master ``status_url`` hop (get_job_status_detailed)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("case_id", "url", "fragment"),
    _DANGEROUS_STATUS_HOSTS,
    ids=[c[0] for c in _DANGEROUS_STATUS_HOSTS],
)
def test_assert_safe_status_url_rejects_dangerous_hosts(
    case_id: str, url: str, fragment: str
) -> None:
    """Loopback / private / metadata hosts rejected even over https."""
    with pytest.raises(ValueError) as exc:
        assert_safe_status_url(url)
    assert fragment.lower() in str(exc.value).lower(), (
        f"case {case_id!r}: expected error containing {fragment!r}, "
        f"got: {exc.value}"
    )


@pytest.mark.parametrize(
    ("label", "url"), _STATUS_BAD_SCHEMES, ids=[c[0] for c in _STATUS_BAD_SCHEMES]
)
def test_assert_safe_status_url_rejects_non_https_schemes(label: str, url: str) -> None:
    """Master status URLs must be https — http / s3 / file are refused."""
    with pytest.raises(ValueError, match=r"scheme must be https"):
        assert_safe_status_url(url)


@pytest.mark.parametrize("url", _PUBLIC_HTTPS_STATUS_OK, ids=lambda u: u[:60])
def test_assert_safe_status_url_accepts_public_https(url: str) -> None:
    """Routable public https status endpoints pass."""
    assert_safe_status_url(url)


@pytest.mark.parametrize(
    ("label", "url"),
    [
        ("empty", ""),
        ("whitespace-only", "   "),
        ("no-host", "https://"),
    ],
)
def test_assert_safe_status_url_rejects_malformed(label: str, url: str) -> None:
    with pytest.raises(ValueError):
        assert_safe_status_url(url)


# ---------------------------------------------------------------------------
# assert_safe_result_url — the result-FILE hop (fetch_job_result, QCD-4560)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("case_id", "url", "fragment"),
    _DANGEROUS_RESULT_HOSTS,
    ids=[c[0] for c in _DANGEROUS_RESULT_HOSTS],
)
def test_assert_safe_result_url_rejects_dangerous_hosts(
    case_id: str, url: str, fragment: str
) -> None:
    """Loopback / private / metadata hosts rejected even over https."""
    with pytest.raises(ValueError) as exc:
        assert_safe_result_url(url)
    assert fragment.lower() in str(exc.value).lower(), (
        f"case {case_id!r}: expected error containing {fragment!r}, got: {exc.value}"
    )


@pytest.mark.parametrize(
    ("label", "url"), _RESULT_BAD_SCHEMES, ids=[c[0] for c in _RESULT_BAD_SCHEMES]
)
def test_assert_safe_result_url_rejects_non_https_schemes(label: str, url: str) -> None:
    """Result files are served over https — everything else is refused.

    The tool layer screens ``s3://`` and non-https URLs with its own friendlier
    message, so these cases only ever fire through the guard if that screen is
    moved or removed. Pinning them here keeps the guard self-sufficient rather
    than dependent on a caller check.
    """
    with pytest.raises(ValueError, match=r"scheme must be https"):
        assert_safe_result_url(url)


@pytest.mark.parametrize("url", _PUBLIC_HTTPS_RESULT_OK, ids=lambda u: u[:60])
def test_assert_safe_result_url_accepts_public_https(url: str) -> None:
    """Qencode temp storage AND third-party destination buckets pass."""
    assert_safe_result_url(url)


@pytest.mark.parametrize(
    ("label", "url"),
    [
        ("empty", ""),
        ("whitespace-only", "   "),
        ("no-host", "https://"),
        ("not-a-string", None),
    ],
)
def test_assert_safe_result_url_rejects_malformed(label: str, url: str | None) -> None:
    with pytest.raises(ValueError):
        assert_safe_result_url(url)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# assert_safe_storage_endpoint — the presigned PUT/GET target the RS streams to
# in download_url_to_bucket. Portal-controlled (trusted) but re-checked as
# defence-in-depth: https + a *.qencode.com host that is not a non-routable IP.
# ---------------------------------------------------------------------------

_DANGEROUS_STORAGE_ENDPOINTS = [
    # non-https
    ("http-not-https", "http://us-west.s3.qencode.com/b/k", "https"),
    # non-routable IP hosts (even if they were qencode, the IP check fires first)
    ("loopback", "https://127.0.0.1/b/k", "loopback"),
    ("private-rfc1918", "https://10.0.0.1/b/k", "private"),
    ("aws-imds", "https://169.254.169.254/b/k", "link-local"),
    # routable but not a qencode host
    ("public-ip", "https://8.8.8.8/b/k", "qencode"),
    ("foreign-host", "https://evil.example/put", "qencode"),
    # suffix look-alikes that must NOT slip past the endswith check
    ("suffix-lookalike-dotless", "https://evilqencode.com/b/k", "qencode"),
    ("suffix-lookalike-subdomain", "https://qencode.com.evil.com/b/k", "qencode"),
]

_STORAGE_ENDPOINT_OK = [
    "https://us-west.s3.qencode.com/bucket/key?X-Amz-Signature=deadbeef",
    "https://eu-central.s3-qa.qencode.com/bucket/key",
    "https://us-west.s3-stage.qencode.com/bucket/key",
    "https://my-bucket.media-storage.us-west.qencode.com/out/result.mp4",
    "https://qencode.com/b/k",
]


@pytest.mark.parametrize(
    ("case_id", "url", "fragment"),
    _DANGEROUS_STORAGE_ENDPOINTS,
    ids=[c[0] for c in _DANGEROUS_STORAGE_ENDPOINTS],
)
def test_assert_safe_storage_endpoint_rejects_dangerous(
    case_id: str, url: str, fragment: str
) -> None:
    """Non-https, non-routable-IP, and non-``*.qencode.com`` targets are refused."""
    with pytest.raises(ValueError) as exc:
        assert_safe_storage_endpoint(url)
    assert fragment.lower() in str(exc.value).lower(), (
        f"case {case_id!r}: expected error containing {fragment!r}, got: {exc.value}"
    )


@pytest.mark.parametrize("url", _STORAGE_ENDPOINT_OK, ids=lambda u: u[:60])
def test_assert_safe_storage_endpoint_accepts_qencode_hosts(url: str) -> None:
    """Legit qencode S3 gateway / CDN hosts over https pass."""
    assert_safe_storage_endpoint(url)


@pytest.mark.parametrize(
    ("label", "url"),
    [
        ("empty", ""),
        ("whitespace-only", "   "),
        ("no-host", "https://"),
    ],
)
def test_assert_safe_storage_endpoint_rejects_malformed(label: str, url: str) -> None:
    with pytest.raises(ValueError):
        assert_safe_storage_endpoint(url)


# ---------------------------------------------------------------------------
# Layer 2 — integration through transcode_video. One per attack class to
# pin "the SSRF check is wired into the tool path AND fires before the
# upstream call". Layer 1 has the exhaustive matrix; this layer is the
# wire-check.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("label", "url"),
    [
        ("loopback-literal", "http://127.0.0.1/v.mp4"),
        ("aws-imds", "http://169.254.169.254/latest/meta-data/"),
        ("hostname-localhost", "http://localhost/v.mp4"),
        ("private-rfc1918", "http://10.0.0.1/v.mp4"),
        ("numeric-127.0.0.1", "http://2130706433/v.mp4"),
    ],
)
async def test_transcode_video_rejects_ssrf_before_upstream(
    respx_with_fake, label: str, url: str
) -> None:
    """``transcode_video`` raises before reaching the Qencode API.

    ``fake.calls == []`` is the load-bearing assertion: without it,
    a refactor that calls the SSRF check *after* an HTTP attempt
    would still pass ``pytest.raises(ValueError)`` (the error would
    just arrive later, with the round-trip cost already paid).
    """
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        with pytest.raises(ValueError):
            await transcode_video(url, [{"output": "mp4"}])
    assert_no_upstream_call(fake)


@pytest.mark.asyncio
async def test_transcode_video_returns_error_for_file_scheme_before_upstream(
    respx_with_fake,
) -> None:
    """A non-allow-listed scheme is returned in-band (QCD-5425), never sent upstream."""
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await transcode_video("file:///etc/passwd", [{"output": "mp4"}])
    assert isinstance(result, dict) and "error" in result, result
    assert "must start with one of" in result["error"]
    assert_no_upstream_call(fake)


@pytest.mark.asyncio
async def test_get_job_status_detailed_skips_loopback_status_url(
    respx_with_fake,
) -> None:
    """Loopback ``status_url`` from compact status is not followed (SSRF wiring).

    ``fake.calls`` must contain only the compact ``/v1/status`` hop — no POST
    to the loopback master URL embedded in the queued response.
    """
    _, fake = respx_with_fake
    token = "ssrf-status-token"
    fake.queue_http(
        "/v1/status",
        json_body={
            "error": 0,
            "statuses": {
                token: {
                    "status": "processing",
                    "percent": 50,
                    "error": 0,
                    "status_url": "https://127.0.0.1/status/ssrf-status-token",
                }
            },
        },
    )
    async with tool_auth_context(scopes=["transcoding:read"]):
        result = await get_job_status_detailed(token)

    assert result["status"] == "processing", result
    assert all(not c.path.startswith("/status/") for c in fake.calls), [
        c.path for c in fake.calls
    ]


# ---------------------------------------------------------------------------
# video_intelligence `media_prompt` — a second attacker-controlled URL that
# Qencode fetches (image-based search). Same SSRF surface as `source`, so the
# check must fire at the tool boundary before any upstream call.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("label", "media_prompt"),
    [
        ("loopback-literal", "http://127.0.0.1/frame.jpg"),
        ("aws-imds", "http://169.254.169.254/latest/meta-data/"),
        ("hostname-localhost", "http://localhost/frame.jpg"),
        ("private-rfc1918", "http://10.0.0.1/frame.jpg"),
        ("numeric-127.0.0.1", "http://2130706433/frame.jpg"),
        ("scheme-file", "file:///etc/passwd"),
    ],
)
async def test_video_intelligence_media_prompt_ssrf_rejected(
    respx_with_fake, label: str, media_prompt: str
) -> None:
    """A dangerous ``media_prompt`` URL is rejected before the upstream call.

    ``media_prompt`` (image-based VI search) is fetched by Qencode just like
    ``source``; without a boundary check it would be an SSRF bypass that the
    ``source`` guard doesn't cover.
    """
    _, fake = respx_with_fake
    entry = {"output": "video_intelligence", "mode": "search", "media_prompt": media_prompt}
    async with tool_auth_context(scopes=["transcoding:write"]):
        with pytest.raises(ValueError):
            await transcode_video("https://example.com/in.mp4", [entry])
    assert_no_upstream_call(fake)


@pytest.mark.asyncio
async def test_start_encode2_raw_media_prompt_ssrf_rejected(respx_with_fake) -> None:
    """Same ``media_prompt`` SSRF guard fires on the raw-query tool path too."""
    _, fake = respx_with_fake
    query = {
        "source": "https://example.com/in.mp4",
        "encoder_version": 2,
        "format": [
            {
                "output": "video_intelligence",
                "mode": "search",
                "media_prompt": "http://169.254.169.254/latest/meta-data/",
            }
        ],
    }
    async with tool_auth_context(scopes=["transcoding:write"]):
        with pytest.raises(ValueError):
            await start_encode2_raw(query)
    assert_no_upstream_call(fake)


@pytest.mark.asyncio
async def test_transcode_video_accepts_public_http_url(respx_with_fake) -> None:
    """Smoke: a benign public URL still works end-to-end after the SSRF check.

    Pairs with the negative cases above — without this we couldn't
    distinguish "SSRF check rejects everything" from "SSRF check
    rejects only bad input".
    """
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:write"]):
        result = await transcode_video(
            "https://example.com/in.mp4", [{"output": "mp4"}]
        )
    assert result.get("task_token"), result
    assert [c.path for c in fake.calls] == ["/v1/create_task", "/v1/start_encode2"]


# ---------------------------------------------------------------------------
# fetch_job_result — the agent hands the URL back in as a plain argument, so
# this is the one SSRF surface where the attacker-controlled value reaches the
# RS's own HTTP client (not Qencode's). Layer 1 above has the matrix; these
# are the wire-checks that the guard sits in the tool path, before the GET.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("label", "url"),
    [
        ("loopback-literal", "https://127.0.0.1/vi/search.json"),
        ("aws-imds", "https://169.254.169.254/latest/meta-data/"),
        ("hostname-localhost", "https://localhost/vi/search.json"),
        ("private-rfc1918", "https://10.0.0.1/vi/search.json"),
        ("numeric-127.0.0.1", "https://2130706433/vi/search.json"),
        ("scheme-http", "http://storage.qencode.com/vi/search.json"),
        ("scheme-file", "file:///etc/passwd"),
        ("scheme-s3", "s3://mybucket/vi/search.json"),
    ],
)
async def test_fetch_job_result_rejects_ssrf_before_fetch(
    respx_with_fake, label: str, url: str
) -> None:
    """No GET leaves the RS for a dangerous result URL."""
    _, fake = respx_with_fake
    async with tool_auth_context(scopes=["transcoding:read"]):
        result = await fetch_job_result(url)
    # A normal tool result (not isError) carrying the reason; nothing fetched.
    assert result["error"]
    assert result["result_content"] == ""
    assert_no_upstream_call(fake)


@pytest.mark.asyncio
async def test_fetch_job_result_accepts_safe_result_url(respx_with_fake) -> None:
    """Positive control: a benign https result file is still read.

    Without this the negative cases above could all pass on a guard that
    rejects every URL.
    """
    _, fake = respx_with_fake
    url = fake.add_result_file(
        "ssrf-ok/video_intelligence/1-0/search.json",
        '{"result": [{"start": 1, "end": 2}]}',
    )
    async with tool_auth_context(scopes=["transcoding:read"]):
        result = await fetch_job_result(url)

    assert result["result_json"] == {"result": [{"start": 1, "end": 2}]}
    assert [c.path for c in fake.calls] == [
        "/results/ssrf-ok/video_intelligence/1-0/search.json"
    ]
