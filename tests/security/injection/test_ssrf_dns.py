"""MCP05: DNS-resolving SSRF guard + IP pinning (QCD-5425). No real network.

OWASP: MCP05 (insecure tool invocation).
"""


from __future__ import annotations

import socket

import pytest

from qencode_mcp import ssrf
from qencode_mcp.ssrf import resolve_public_ips
from qencode_mcp.storage import SourceRejectedError, stream_source_to_presigned_put


def _fake_getaddrinfo(*addrs: str):
    async def _impl(self, host, port, **kw):  # noqa: ARG001
        out = []
        for a in addrs:
            fam = socket.AF_INET6 if ":" in a else socket.AF_INET
            out.append((fam, socket.SOCK_STREAM, 6, "", (a, port)))
        return out

    return _impl


@pytest.fixture
def dns(monkeypatch):
    def _set(*addrs: str) -> None:
        monkeypatch.setattr(
            "asyncio.base_events.BaseEventLoop.getaddrinfo", _fake_getaddrinfo(*addrs)
        )

    return _set


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "addr",
    [
        "169.254.169.254",  # cloud metadata
        "10.0.0.5",  # VPC
        "172.16.3.4",
        "192.168.1.1",
        "127.0.0.1",
        "100.64.0.1",  # CGNAT
        "0.0.0.0",  # noqa: S104
        "224.0.0.1",
        "::1",
        "fe80::1",
        "fc00::1",  # ULA
        "::ffff:127.0.0.1",  # v4-mapped loopback
        "::ffff:169.254.169.254",
        "64:ff9b::a9fe:a9fe",  # NAT64 -> metadata
        "2002:a9fe:a9fe::1",  # 6to4 -> metadata
    ],
)
async def test_hostname_resolving_to_internal_ip_is_rejected(dns, addr: str) -> None:
    dns(addr)
    with pytest.raises(ValueError, match="non-routable"):
        await resolve_public_ips("evil.example.com", 443)


@pytest.mark.asyncio
async def test_one_bad_record_rejects_whole_host(dns) -> None:
    dns("93.184.216.34", "169.254.169.254")
    with pytest.raises(ValueError, match="non-routable"):
        await resolve_public_ips("mixed.example.com", 443)


@pytest.mark.asyncio
async def test_public_host_returns_vetted_addresses(dns) -> None:
    dns("93.184.216.34")
    assert await resolve_public_ips("example.com", 443) == ["93.184.216.34"]


@pytest.mark.asyncio
async def test_unresolvable_host_rejected(monkeypatch) -> None:
    async def boom(self, *a, **k):
        raise socket.gaierror("nope")

    monkeypatch.setattr("asyncio.base_events.BaseEventLoop.getaddrinfo", boom)
    with pytest.raises(ValueError, match="could not be resolved"):
        await resolve_public_ips("nx.example.com", 443)


def test_mapped_literal_rejected_by_sync_guard() -> None:
    with pytest.raises(ValueError, match="non-routable"):
        ssrf.assert_safe_source_url("https://[::ffff:127.0.0.1]/x")


@pytest.mark.asyncio
@pytest.mark.parametrize("url", ["http://example.com/a", "https://example.com:8080/a"])
async def test_stream_rejects_http_and_odd_ports(url: str) -> None:
    with pytest.raises(SourceRejectedError):
        await stream_source_to_presigned_put(url, "https://x.s3.qencode.com/k")


@pytest.mark.asyncio
async def test_stream_to_metadata_hostname_never_connects(dns) -> None:
    """Hostname -> 169.254.169.254: refused before any connection, nothing fetched."""
    dns("169.254.169.254")
    with pytest.raises(SourceRejectedError, match="non-routable"):
        await stream_source_to_presigned_put(
            "https://169-254-169-254.nip.io/metadata", "https://x.s3.qencode.com/k"
        )


@pytest.mark.asyncio
async def test_tool_returns_invalid_source_not_iserror(dns) -> None:
    """A host resolving to metadata is a normal tool result, not an MCP error."""
    from qencode_mcp.server import download_url_to_bucket
    from tests.unit.test_storage_tools import _fake_storage_portal, tool_auth_context

    dns("169.254.169.254")
    router, fake = _fake_storage_portal()
    fake.add_bucket("b")
    try:
        async with tool_auth_context():
            result = await download_url_to_bucket(
                "https://169-254-169-254.nip.io/x", "b", "k"
            )
    finally:
        router.stop()
    assert result["status"] == "invalid_source"
    assert result["size_bytes"] == 0


def test_is_local_address_detects_own_interface_only() -> None:
    import ipaddress

    assert ssrf._is_local_address(ipaddress.ip_address("127.0.0.1")) is True
    assert ssrf._is_local_address(ipaddress.ip_address("93.184.216.34")) is False


@pytest.mark.asyncio
async def test_host_resolving_to_this_servers_own_public_ip_is_rejected(
    dns, monkeypatch
) -> None:
    """An address bound to this host is refused like loopback."""
    dns("93.184.216.35")
    monkeypatch.setattr(ssrf, "_is_local_address", lambda ip: str(ip) == "93.184.216.35")
    with pytest.raises(ValueError, match="this server itself"):
        await resolve_public_ips("mcp-qa.example.com", 443)


@pytest.mark.asyncio
async def test_fetch_job_result_hostname_to_metadata_is_normal_result(dns) -> None:
    """DNS -> 169.254.169.254 gives an {error} result, not an MCP error."""
    from qencode_mcp.server import fetch_job_result
    from tests.unit.test_storage_tools import tool_auth_context

    dns("169.254.169.254")
    async with tool_auth_context():
        result = await fetch_job_result("https://169-254-169-254.nip.io/user-data")
    assert "non-routable" in result["error"]
    assert result["result_content"] == ""
