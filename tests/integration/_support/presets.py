"""Canonical ``qa_*`` output presets shared by every L3 test.

Phase 2 §"Prerequisites" requires "canonical presets with ``qa_`` prefix"
so the same minimal happy-path config isn't redefined inline in every
test. Concentrating them here gives us two wins:

* When the Qencode defaults shift (encoder version bump, codec rename,
  param rename), exactly one place changes — every test follows.
* Code review can compare a job submission against the canonical preset
  it claims to be using; deviations are an explicit signal rather than
  a silent copy-paste drift.

Every factory returns a **fresh dict** so callers may mutate the result
(adding a ``destination``, tweaking a bitrate for one test, etc.) without
poisoning other tests' copies.

Naming: ``qa_<shape>_<purpose>``. Don't rename — the ``qa_`` prefix is
explicitly required by the Phase 2 spec so artefacts produced by these
presets are greppable in QA dashboards.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


def qa_mp4_240p_baseline() -> dict[str, Any]:
    """Smallest viable mp4 output spec — single 240p rendition with audio.

    Used by every happy-path / E2E test that needs *any* transcode result.
    Mirrors the composition defaults documented in ``SERVER_INSTRUCTIONS``:
    ``libfdk_aac`` for audio, ``optimize_bitrate`` over two-pass,
    ``resolution`` rather than ``height``.
    """
    return {
        "output": "mp4",
        "video_codec": "libx264",
        "audio_codec": "libfdk_aac",
        "resolution": 240,
        "optimize_bitrate": 1,
        "audio_bitrate": 64,
    }


def qa_mp4_240p_no_audio() -> dict[str, Any]:
    """mp4 rendition with no audio track — for use with ``tiny_mp4_no_audio``.

    Demanding ``audio_bitrate`` on a stream with no source audio is a
    known Qencode pitfall (the job either fails outright or produces a
    silent track depending on encoder version). Tests covering the
    no-audio source MUST use this preset, not ``qa_mp4_240p_baseline``.
    """
    return {
        "output": "mp4",
        "video_codec": "libx264",
        "resolution": 240,
        "optimize_bitrate": 1,
    }


def qa_thumbnails_default() -> dict[str, Any]:
    """Single mid-duration thumbnail — used by E2E thumbnails / poster tests.

    Uses ``output: thumbnail`` (singular) rather than ``thumbnails``
    (plural). Plural requires ``interval`` to be set — without it the
    Qencode encoder raises a Python KeyError on "interval" even if
    ``number`` is provided (observed on api-qa, May 2026). Singular only
    needs a ``time`` fraction and is exactly the right shape for the
    "one HEAD-able image" check the E2E test wants. See
    ``docs/recipes/thumbnails.md`` for the canonical recipes.
    """
    return {
        "output": "thumbnail",
        "time": 0.5,
        "image_format": "jpg",
        "resolution": 240,
    }


def qa_hls_abr_2_rendition() -> dict[str, Any]:
    """advanced_hls ladder with two renditions for ABR-shape tests.

    Returns a single format-entry dict whose ``stream[]`` array carries
    the per-rendition params (per docs/best-practices.md). Callers wrap
    it in a one-element ``outputs`` list, the same way they would any
    other entry.
    """
    return {
        "output": "advanced_hls",
        "stream": [
            {
                "video_codec": "libx264",
                "audio_codec": "libfdk_aac",
                "resolution": 240,
                "video_bitrate": 200,
                "audio_bitrate": 64,
            },
            {
                "video_codec": "libx264",
                "audio_codec": "libfdk_aac",
                "resolution": 360,
                "video_bitrate": 400,
                "audio_bitrate": 64,
            },
        ],
    }


PRESETS: dict[str, Callable[[], dict[str, Any]]] = {
    "qa_mp4_240p_baseline": qa_mp4_240p_baseline,
    "qa_mp4_240p_no_audio": qa_mp4_240p_no_audio,
    "qa_thumbnails_default": qa_thumbnails_default,
    "qa_hls_abr_2_rendition": qa_hls_abr_2_rendition,
}
