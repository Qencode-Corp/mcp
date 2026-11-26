"""Server-side fetch of a completed job's result file (QCD-4560).

Several Qencode outputs write their real answer to a *file*, not into the
``/v1/status`` payload — the status only carries a pointer (``texts[].url`` +
``storage.names.<type>``). Affected outputs and their file types:

* ``video_intelligence`` → ``description.json`` / ``categorization.json`` /
  ``moderation.json`` / ``custom.json`` / ``search.json``
* ``ai_detection`` → ``ai_detection.json``
* ``vmaf`` → ``<name>.json`` (per-frame + aggregate scores)
* ``metadata`` → ``<name>.json`` (ffprobe-style)
* ``speech_to_text`` → ``transcript.txt`` / ``timestamps.json`` /
  ``subtitles.srt`` / ``subtitles.vtt`` (+ ``-<lang>`` suffix for translations)

Agents whose built-in web fetch is blocked cannot open that URL themselves —
the temp-storage bucket answers ``robots.txt`` with a 403 (robots-respecting
fetchers treat that as "disallow all") and sits behind Cloudflare bot
management. This module fetches the file server-side, where those barriers do
not apply, so ``fetch_job_result`` can return the text/JSON inline.

Two constraints mirror ``storage.py``:

* **Bounded, redirect-free fetch.** We do not follow redirects (a 3xx could
  point at an RS-adjacent host the SSRF guard never saw) and cap total bytes
  so a mislabelled media URL cannot make the RS stream unbounded data (MCP10).
* **Text-only.** Result deliverables are small text/JSON files; binary media
  (mp4 / jpg / …) is refused at the tool layer — the caller should hand the
  URL to the user or use ``get_download_url`` instead.
"""

from __future__ import annotations

from posixpath import splitext
from urllib.parse import urlsplit

import httpx

from .storage import pinned_transport

MAX_RESULT_BYTES: int = 5 * 1024 * 1024
"""Hard ceiling on bytes read from one result file (5 MiB).

Result JSONs are tiny (the QCD-4560 repro was 1299 bytes); a long
speech-to-text transcript with several translations is the realistic upper
end and still fits comfortably. A larger body is truncated, not an error, so
the agent still gets a usable prefix and a ``truncated`` flag.
"""

_FETCH_TIMEOUT = httpx.Timeout(connect=15.0, read=30.0, write=15.0, pool=15.0)

# Extensions we will inline as text. Decided by extension FIRST because S3 /
# DigitalOcean Spaces frequently mislabel content-type (``octet-stream`` for a
# ``.json``/``.txt``), so the filename is the more reliable signal.
TEXT_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".json",
        ".txt",
        ".srt",
        ".vtt",
        ".webvtt",
        ".ass",
        ".xml",
        ".m3u8",
        ".mpd",
        ".csv",
        ".log",
    }
)

# Extensions we refuse outright (binary media) — no fetch, clear guidance.
BINARY_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".mp4",
        ".webm",
        ".mov",
        ".mkv",
        ".m4v",
        ".ts",
        ".m4s",
        ".mp3",
        ".m4a",
        ".aac",
        ".flac",
        ".wav",
        ".ogg",
        ".opus",
        ".gif",
        ".jpg",
        ".jpeg",
        ".png",
        ".webp",
        ".bmp",
        ".tif",
        ".tiff",
        ".zip",
        ".gz",
        ".tar",
        ".bin",
    }
)

# Content-type prefixes/substrings that denote text when the extension is
# absent or unknown. Kept permissive because upstream types vary.
_TEXT_CONTENT_TYPES: tuple[str, ...] = (
    "application/json",
    "text/",
    "application/xml",
    "application/x-subrip",
    "application/dash+xml",
    "application/vnd.apple.mpegurl",
    "application/x-mpegurl",
    "+json",
    "+xml",
)


def url_extension(url: str) -> str:
    """Return the lowercased file extension of ``url``'s path (``""`` if none)."""
    path = urlsplit(url).path
    return splitext(path)[1].lower()


def is_binary_extension(url: str) -> bool:
    return url_extension(url) in BINARY_EXTENSIONS


def looks_like_text(url: str, content_type: str) -> bool:
    """Decide whether a fetched body should be inlined as text.

    Text if the extension is in the text allow-list, OR (extension unknown /
    absent) the content-type looks textual. A known *binary* extension always
    returns ``False`` even if the server mislabels the content-type.
    """
    ext = url_extension(url)
    if ext in BINARY_EXTENSIONS:
        return False
    if ext in TEXT_EXTENSIONS:
        return True
    ct = (content_type or "").split(";", 1)[0].strip().lower()
    return any(marker in ct for marker in _TEXT_CONTENT_TYPES)


async def fetch_result_bytes(
    url: str,
    *,
    max_bytes: int = MAX_RESULT_BYTES,
) -> tuple[bytes, str, bool]:
    """Fetch ``url`` and return ``(body, content_type, truncated)``.

    Reads at most ``max_bytes`` (``truncated`` is ``True`` when the source had
    more). Raises ``ValueError`` if the source responds with a redirect and
    ``httpx.HTTPStatusError`` if it returns a 4xx/5xx.
    """
    chunks: list[bytes] = []
    total = 0
    truncated = False

    async with httpx.AsyncClient(
        timeout=_FETCH_TIMEOUT, follow_redirects=False, transport=pinned_transport()
    ) as http, http.stream("GET", url) as resp:
        if resp.is_redirect:
            raise ValueError(
                f"result URL returned a redirect ({resp.status_code}); "
                f"pass the final direct URL instead."
            )
        resp.raise_for_status()
        content_type = resp.headers.get("content-type", "")
        async for chunk in resp.aiter_bytes():
            if total + len(chunk) > max_bytes:
                remaining = max_bytes - total
                if remaining > 0:
                    chunks.append(chunk[:remaining])
                    total += remaining
                truncated = True
                break
            chunks.append(chunk)
            total += len(chunk)

    return b"".join(chunks), content_type, truncated
