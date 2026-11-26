"""Knowledge base loader for the Qencode MCP server.

Loads markdown recipes and reference docs at startup and exposes them via:
- `RESOURCES` — a flat map of URI → content callable, used to register
  one MCP resource per file.
- `search(query)` — substring/keyword search over titles + frontmatter +
  filenames, returning a ranked list of matching URIs with snippets.

Docs live in `qencode_mcp/docs/` and are read from disk lazily so editors
can hot-reload them without restarting the server.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

_DOCS_DIR = Path(__file__).resolve().parent / "docs"

# URI scheme for all Qencode resources. Stable contract — agents may
# embed these URIs in suggestions to users.
URI_SCHEME = "qencode://"


@dataclass(frozen=True)
class DocEntry:
    """One entry in the knowledge base."""
    uri: str
    path: Path
    title: str
    summary: str  # short blurb from frontmatter or first paragraph
    tags: tuple[str, ...]  # extracted keywords for search

    def read(self) -> str:
        """Return the file's full content."""
        return self.path.read_text(encoding="utf-8")


def _strip_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """Return (frontmatter_dict, body) for a markdown file with YAML-ish frontmatter."""
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---\n", 4)
    if end == -1:
        return {}, text
    fm_block = text[4:end]
    body = text[end + 5 :]
    fm: dict[str, str] = {}
    for line in fm_block.splitlines():
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        fm[key.strip()] = value.strip()
    return fm, body


def _title_from(text: str, fallback: str) -> str:
    """Find the first H1 in the markdown body or fall back."""
    m = re.search(r"^#\s+(.+)$", text, re.MULTILINE)
    return m.group(1).strip() if m else fallback


def _build_entries() -> dict[str, DocEntry]:
    """Walk the docs dir and build the URI → DocEntry map."""
    entries: dict[str, DocEntry] = {}

    # Top-level reference docs
    for name in ("best-practices", "storage", "livestream", "gotchas", "error-codes", "player"):
        p = _DOCS_DIR / f"{name}.md"
        if not p.is_file():
            continue
        text = p.read_text(encoding="utf-8")
        fm, body = _strip_frontmatter(text)
        title = fm.get("title") or _title_from(body, name)
        summary = fm.get("description") or _first_paragraph(body)
        tags = _build_tags(name, title, summary, body)
        uri = f"{URI_SCHEME}docs/{name}"
        entries[uri] = DocEntry(uri=uri, path=p, title=title, summary=summary, tags=tags)

    # Schema digest
    digest = _DOCS_DIR / "schema-digest.md"
    if digest.is_file():
        text = digest.read_text(encoding="utf-8")
        title = _title_from(text, "Qencode Transcoding API — Schema Digest")
        summary = "Full per-endpoint schema dump: every attribute, type, required flag, and one-line description."
        uri = f"{URI_SCHEME}schema/digest"
        entries[uri] = DocEntry(
            uri=uri,
            path=digest,
            title=title,
            summary=summary,
            tags=("schema", "attributes", "endpoints", "reference"),
        )

    # Recipes
    recipes_dir = _DOCS_DIR / "recipes"
    if recipes_dir.is_dir():
        for p in sorted(recipes_dir.glob("*.md")):
            text = p.read_text(encoding="utf-8")
            fm, body = _strip_frontmatter(text)
            slug = p.stem
            title = fm.get("title") or _title_from(body, slug)
            summary = fm.get("when_to_use") or _first_paragraph(body)
            tags = _build_tags(slug, title, summary, body)
            uri = f"{URI_SCHEME}recipe/{slug}"
            entries[uri] = DocEntry(uri=uri, path=p, title=title, summary=summary, tags=tags)

    return entries


def _first_paragraph(text: str) -> str:
    """Pull the first non-heading paragraph from the markdown body."""
    for chunk in text.split("\n\n"):
        stripped = chunk.strip()
        if stripped and not stripped.startswith("#"):
            return re.sub(r"\s+", " ", stripped)[:280]
    return ""


def _build_tags(slug: str, title: str, summary: str, body: str) -> tuple[str, ...]:
    """Extract keyword tags for search — slug parts, title words, body keywords."""
    bag = set()
    for token in re.split(r"[\s_/\-,.()]+", slug + " " + title.lower()):
        if len(token) > 2:
            bag.add(token.lower())
    # Pick up explicit keywords commonly searched
    for kw in (
        "hls", "dash", "mp4", "mp3", "m4a", "flac", "audio", "video", "thumbnail",
        "thumbnails", "smart", "smart_thumbnail", "abr", "ladder", "drm", "widevine",
        "playready", "fairplay", "ezdrm", "buydrm", "expressplay", "aes-128", "aes128",
        "encryption", "subtitles", "captions", "speech-to-text", "stt", "transcribe",
        "translate", "diarization", "speakers", "metadata", "av1", "h264", "h265", "hevc",
        "stitch", "concatenate", "callback", "webhook", "incremental", "refresh_playlist",
        "per-title", "optimize_bitrate", "reliability", "retry", "soft-fail", "warning",
        "destination", "storage", "s3", "r2", "azure", "ftp", "sftp", "b2", "backblaze",
        "error", "troubleshoot", "schema", "encoder_version", "stream", "watermark", "logo",
        "trim", "clip", "rotate", "deinterlace", "hdr", "sdr", "360", "vr180", "vr_mode",
        "vr-mode", "flatten", "stereoscopic", "fisheye", "equirectangular", "vmaf",
        "quality", "intelligence", "moderation", "ai-detection", "provenance", "analyze",
        "search", "m4a", "duration", "upscale", "ai-upscale", "ai_upscale", "ai-upscaling",
        "super-resolution", "html", "overlay", "waveform", "smart_crop", "smart-crop",
        "lcevc", "forensic", "doverunner", "repack", "remux", "transmux",
        "livestream", "rtmp", "obs", "simulcast", "dvr", "playback",
    ):
        if kw in body.lower() or kw in title.lower():
            bag.add(kw)
    return tuple(sorted(bag))


# Load once at import; entries are lightweight (no file body read up front).
RESOURCES: dict[str, DocEntry] = _build_entries()


def get(uri: str) -> str | None:
    """Read the content for a URI, or None if unknown."""
    entry = RESOURCES.get(uri)
    return entry.read() if entry else None


@dataclass(frozen=True)
class SearchHit:
    uri: str
    title: str
    summary: str
    score: int


def search(query: str, limit: int = 8) -> list[SearchHit]:
    """Score every entry against the query and return the top matches.

    Scoring is intentionally simple: split the query on whitespace, count
    matches in (title × 4) + (tags × 3) + (summary × 1). Ties broken by URI.
    """
    if not query.strip():
        return []
    terms = [t.lower() for t in re.split(r"\s+", query.strip()) if t]
    hits: list[SearchHit] = []
    for entry in RESOURCES.values():
        title_l = entry.title.lower()
        summary_l = entry.summary.lower()
        score = 0
        for t in terms:
            if t in title_l:
                score += 4
            if t in entry.tags:
                score += 3
            if t in summary_l:
                score += 1
        if score > 0:
            hits.append(
                SearchHit(uri=entry.uri, title=entry.title, summary=entry.summary, score=score)
            )
    hits.sort(key=lambda h: (-h.score, h.uri))
    return hits[:limit]


def list_all() -> list[DocEntry]:
    """Return all entries (for diagnostics, tooling, etc.)."""
    return list(RESOURCES.values())
