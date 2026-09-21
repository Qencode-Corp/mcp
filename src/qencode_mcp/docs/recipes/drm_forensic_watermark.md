---
recipe: drm_forensic_watermark
title: DoveRunner forensic watermark (invisible A/B HLS)
when_to_use: User wants invisible leak-tracing watermarking (session ID recoverable from a leaked copy), not a visible logo/HTML overlay and not DRM license control.
output_count: 1 advanced_hls format block (produces two variant trees, /0 and /1)
needs_destination: optional — omit and both variants go to 24-hour temp storage (warn the user). A folder prefix without a trailing slash is required to keep both trees. Never fabricate a destination.
based_on: content/tutorials/transcoding/drm/forensic_watermarking.md
---

# Recipe — Forensic watermarking (DoveRunner)

Forensic watermarking embeds an **invisible** identifier into frames. If the video leaks, DoveRunner can recover which viewer session it came from. This is **not** DRM (access control) and **not** a visible `logo`.

Qencode encodes the source **twice** (symbol 0 and symbol 1) into two complete HLS trees under `/0/` and `/1/`. A CDN embedder mixes segments per session. Billing is encoding-minutes × 2.

**Requires `encoder_version: 2`.** `output` must be `advanced_hls`. Video codec: **libx264 only**. GOP is forced to 2-second closed GOPs (`scenecut=0`).

Needs a DoveRunner account: `doverunner_wm_key` (base64 watermark key) and `doverunner_access_key`.

## query JSON

```json
{
  "query": {
    "source": "https://example.com/input.mp4",
    "encoder_version": 2,
    "format": [
      {
        "output": "advanced_hls",
        "segment_duration": 2,
        "forensic_watermark": {
          "doverunner_wm_key": "YOUR_DOVERUNNER_WM_KEY",
          "doverunner_access_key": "YOUR_DOVERUNNER_ACCESS_KEY"
        },
        "stream": [
          {
            "video_codec": "libx264",
            "audio_codec": "libfdk_aac",
            "size": "1920x1080",
            "bitrate": "5000",
            "framerate": "30",
            "keyframe": "60"
          },
          {
            "video_codec": "libx264",
            "audio_codec": "libfdk_aac",
            "size": "1280x720",
            "bitrate": "2500",
            "framerate": "30",
            "keyframe": "60"
          }
        ]
      }
    ]
  }
}
```

`stream[]` is still required (HLS). Do not use `optimize_bitrate: 1` here unless the user asks — the tutorial uses explicit bitrates so A/B variants stay aligned.

## Output layout

```text
<destination>/
  0/   ← variant A (wm_symbol 0)
    playlist.m3u8
    …
  1/   ← variant B (wm_symbol 1)
    playlist.m3u8
    …
```

Completed status `videos[].meta.wm_symbol` is `0` or `1`. Qencode only does the A/B encode; session mixing and leak detection are DoveRunner / CDN.

## Schema pointers

- `start_encode2.query.format[].forensic_watermark.doverunner_wm_key`
- `start_encode2.query.format[].forensic_watermark.doverunner_access_key`

See also: `qencode://recipe/watermark_logo` (visible overlay), `qencode://recipe/drm_doverunner` (DoveRunner **DRM** / CPIX, different product), `qencode://docs/gotchas` §20.

## Gotchas

- **Wrong recipe trap:** a logo, lower-third, or HTML overlay is `logo`, not `forensic_watermark`.
- HLS only, encoder v2, H.264 only. Other outputs / codecs are rejected.
- Doubles encode cost. Tell the user before submit.
- Do not invent DoveRunner credentials. If the user has none, stop and send them to DoveRunner — do not substitute a PNG watermark.
- Disclose 24-hour temp storage when `destination` is omitted.
