"""Test factories for fake Qencode transcoding args."""

from __future__ import annotations

from typing import Any


def make_mp4_output(**overrides: Any) -> dict[str, Any]:
    spec: dict[str, Any] = {
        "output": "mp4",
        "video_codec": "libx264",
        "audio_codec": "libfdk_aac",
        "resolution": 720,
        "optimize_bitrate": 1,
    }
    spec.update(overrides)
    return spec


def make_transcode_query(
    source: str = "https://example.com/input.mp4",
    *,
    outputs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {"source": source, "format": outputs or [make_mp4_output()]}
