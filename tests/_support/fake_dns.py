"""Offline DNS for tests: every non-literal hostname resolves to a public IP.

Fake source hosts (cdn.example.com, ...) do not resolve without a network, and
the ingest SSRF guard now resolves names. Individual tests override this with
their own ``getaddrinfo`` patch (see tests/security/injection/test_ssrf_dns.py).
"""

from __future__ import annotations

import ipaddress
import socket

import pytest

PUBLIC_TEST_IP = "93.184.216.34"


def install(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _getaddrinfo(self, host, port, **kwargs):  # noqa: ARG001
        try:
            ipaddress.ip_address(str(host).strip("[]"))
        except ValueError:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_TEST_IP, port))]
        return await _real(self, host, port, **kwargs)

    _real = __import__("asyncio").base_events.BaseEventLoop.getaddrinfo
    monkeypatch.setattr("asyncio.base_events.BaseEventLoop.getaddrinfo", _getaddrinfo)
