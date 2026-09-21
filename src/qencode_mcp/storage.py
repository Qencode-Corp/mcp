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

import httpx

MAX_TRANSFER_BYTES: int = 10 * 1024 * 1024 * 1024
"""Hard ceiling on bytes streamed in one ``download_url_to_bucket`` call (10 GiB)."""

_TRANSFER_TIMEOUT = httpx.Timeout(connect=15.0, read=60.0, write=60.0, pool=15.0)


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
    ``ValueError`` if it exceeds ``max_bytes``, and ``httpx.HTTPStatusError``
    if either the source GET or the presigned PUT returns a 4xx/5xx.
    """
    total = 0

    async with httpx.AsyncClient(
        timeout=_TRANSFER_TIMEOUT, follow_redirects=False
    ) as http, http.stream("GET", source_url) as src:
        if src.is_redirect:
            raise SourceRedirectError(
                src.status_code, src.headers.get("location")
            )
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
