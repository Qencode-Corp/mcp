"""Loader for the seed video manifest (``_seed/resources.json``)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

_MANIFEST = Path(__file__).resolve().parent.parent / "_seed" / "resources.json"


@dataclass(frozen=True)
class SeedVideo:
    name: str
    url: str
    duration_seconds: int
    approx_bytes: int
    container: str
    video_codec: str
    audio_codec: str | None


def _is_placeholder(url: str) -> bool:
    return "REPLACE-ME" in url or "example.com" in url


def load_videos() -> dict[str, SeedVideo]:
    raw = json.loads(_MANIFEST.read_text())
    out: dict[str, SeedVideo] = {}
    for name, entry in raw.get("videos", {}).items():
        out[name] = SeedVideo(
            name=name,
            url=entry["url"],
            duration_seconds=entry["duration_seconds"],
            approx_bytes=entry["approx_bytes"],
            container=entry["container"],
            video_codec=entry["video_codec"],
            audio_codec=entry.get("audio_codec"),
        )
    return out


def real_videos_available() -> bool:
    """True iff the manifest has at least one non-placeholder URL."""
    return any(not _is_placeholder(v.url) for v in load_videos().values())
