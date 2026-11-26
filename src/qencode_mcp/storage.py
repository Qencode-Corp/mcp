"""Server-side byte transfer for ``download_url_to_bucket``.

The tool fetches a public ``source_url`` and streams the bytes into a
short-lived presigned PUT URL minted by the portal. This module owns just that
transfer so ``server/tools.py`` stays a thin tool layer.

Two constraints from the storage endpoint contract (§6) are load-bearing:

* **No extra headers on the PUT.** The presigned signature covers ``host`` only;
  adding ``Content-Type`` or any ``x-amz-*`` (checksum) header invalidates it and
  the Qencode gateway answers 400. So we send the body and nothing else.
* **Bounded, redirect-free fetch.** We do not follow redirects on the source
  GET — a 3xx could point at an RS-adjacent host that ``assert_safe_source_url``
  never saw (redirect-based SSRF) — and we cap total bytes so a malicious source
  cannot make the RS stream unbounded data (MCP10).
"""

from __future__ import annotations

from urllib.parse import urlsplit

import httpcore
import httpx

from .ssrf import resolve_public_ips

MAX_TRANSFER_BYTES: int = 10 * 1024 * 1024 * 1024
"""Hard ceiling on bytes streamed in one ``download_url_to_bucket`` call (10 GiB)."""

_TRANSFER_TIMEOUT = httpx.Timeout(connect=15.0, read=60.0, write=60.0, pool=15.0)


RETRYABLE_CLIENT_STATUSES: frozenset[int] = frozenset({408, 425, 429})
"""4xx codes that mean "try again later", not "wrong URL" (timeout, too
early, rate limited). They stay errors so throttling shows in the stats."""


def is_agent_client_error(status_code: int) -> bool:
    """True for a 4xx that means the URL is wrong, not that the host is busy."""
    return 400 <= status_code < 500 and status_code not in RETRYABLE_CLIENT_STATUSES


class SourceClientError(ValueError):
    """Source GET returned a 4xx that means the URL did not serve a file.

    This is an agent-recoverable miss (a download page, a dead id, a private
    link). The tool returns it as a normal result. A source 5xx, or a
    408/425/429 (see ``RETRYABLE_CLIENT_STATUSES``), still raises: the remote
    server failed or is busy, and that stays an MCP error.
    """

    def __init__(self, status_code: int) -> None:
        self.status_code = status_code
        super().__init__(
            f"source_url returned HTTP {status_code}. The file was not downloaded. "
            "Pass a direct https URL that serves the file itself. "
            "Do not retry this same URL."
        )


class _PinnedBackend(httpcore.AnyIOBackend):
    """Network backend that resolves, vets and pins the IP for every connection.

    httpx hands the original hostname to the backend, so TLS SNI, certificate
    validation and the ``Host`` header all stay on the real name while the TCP
    connection goes only to an address ``resolve_public_ips`` approved. Resolution
    happens exactly once per connection, so a rebinding DNS server cannot answer
    "public" for the check and "169.254.169.254" for the connect (SSRF).
    """

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        try:
            addresses = await resolve_public_ips(host, port)
        except ValueError as exc:
            raise httpcore.ConnectError(str(exc)) from exc
        last: Exception | None = None
        for addr in addresses:
            try:
                return await super().connect_tcp(
                    addr, port, timeout, local_address, socket_options
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                last = exc
        assert last is not None
        raise last


def pinned_transport() -> httpx.AsyncHTTPTransport:
    transport = httpx.AsyncHTTPTransport()
    # httpx 0.28.1 is exact-pinned; httpcore's pool takes a network backend but
    # httpx does not expose it, so swap it in on the freshly built transport.
    transport._pool._network_backend = _PinnedBackend()  # noqa: SLF001
    return transport


class SourceRejectedError(ValueError):
    """``source_url`` is not fetchable by policy (scheme, port or non-public host).

    A mistake in the caller's input, not a server fault: the tool layer turns it
    into a normal ``invalid_source`` result instead of an MCP error.
    """


class SourceRedirectError(ValueError):
    """Source GET returned 3xx. We never follow it (redirect-based SSRF).

    ``location`` is the raw ``Location`` header when present so the tool can
    hand a public final URL back to the agent without fetching it.
    """

    def __init__(self, status_code: int, location: str | None = None) -> None:
        self.status_code = status_code
        self.location = (location or "").strip() or None
        super().__init__(
            f"source_url returned a redirect ({status_code}); "
            f"pass the final direct URL instead."
        )


async def stream_source_to_presigned_put(
    source_url: str,
    put_url: str,
    *,
    max_bytes: int = MAX_TRANSFER_BYTES,
) -> int:
    """Fetch ``source_url`` and PUT its bytes to ``put_url``; return byte count.

    Raises :class:`SourceRedirectError` if the source responds with a redirect,
    :class:`SourceClientError` if the source GET returns a 4xx other than
    408/425/429, ``ValueError`` if it exceeds ``max_bytes``, and
    ``httpx.HTTPStatusError`` if the source GET returns 5xx or 408/425/429, or
    the presigned PUT returns 4xx/5xx. A read timeout propagates
    as an httpx timeout.
    """
    total = 0

    parsed = urlsplit(source_url)
    if parsed.scheme.lower() != "https":
        raise SourceRejectedError("`source_url` must use https.")
    try:
        port = parsed.port
    except ValueError:
        raise SourceRejectedError("`source_url` has an invalid port.") from None
    if port not in (None, 443):
        raise SourceRejectedError("`source_url` must use the default https port (443).")
    try:
        # Fail fast with a clear message; the pinned backend re-resolves and
        # vets again at connect time, which is what defeats DNS rebinding.
        await resolve_public_ips(parsed.hostname or "", port or 443)
    except ValueError as exc:
        raise SourceRejectedError(str(exc)) from None

    async with httpx.AsyncClient(
        timeout=_TRANSFER_TIMEOUT, follow_redirects=False, transport=pinned_transport()
    ) as source_http, httpx.AsyncClient(
        timeout=_TRANSFER_TIMEOUT, follow_redirects=False
    ) as http, source_http.stream("GET", source_url) as src:
        if src.is_redirect:
            raise SourceRedirectError(
                src.status_code, src.headers.get("location")
            )
        if is_agent_client_error(src.status_code):
            raise SourceClientError(src.status_code)
        src.raise_for_status()

        async def _body():
            nonlocal total
            async for chunk in src.aiter_bytes():
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError(
                        f"source exceeds the max transfer size of {max_bytes} bytes."
                    )
                yield chunk

        resp = await http.put(put_url, content=_body())
        resp.raise_for_status()

    return total
