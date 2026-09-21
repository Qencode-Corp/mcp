---
recipe: vr_mode
title: VR Mode (vr_mode) — flatten VR180/360 stereoscopic to flat 2D
when_to_use: User has VR180 or 360 stereoscopic source (side-by-side or top-bottom) and wants a normal flat 2D deliverable — not immersive playback. Distinct from inject_360_metadata (keep immersive + embed spatial tags).
output_count: 1
needs_destination: optional (defaults to 24-hour temp storage — warn the user)
based_on: https://docs.qencode.com/tutorials/transcoding/vr-mode/
---

# Recipe — VR Mode (flatten to 2D)

**VR Mode** auto-detects VR180/360 stereoscopic video and converts it to a **flat 2D** output during transcode. The encoder detects stereo layout (side-by-side or top-bottom) and projection (equirectangular or fisheye), then extracts a front-facing flat perspective.

This is **not** `inject_360_metadata` / `qencode://recipe/vr_360`. That recipe keeps content immersive and embeds spatial metadata for VR players. Use **this** recipe when the user wants ordinary flat video (web, social, non-VR players).

**Requires `encoder_version: 2`.**

## Parameter

| Mode | Value | Description |
|------|-------|-------------|
| Disabled | `0` | Default. No VR detection; transcode normally. |
| Auto-detect | `1` | Detect VR180/360 and flatten to 2D if confirmed. |

If VR content is detected, output resolution is adjusted from the extracted field of view — you do not need to precalculate it.

## Minimal MP4 request

Set `vr_mode: 1` on the format object:

```json
{
  "query": {
    "source": "https://example.com/vr180_sbs.mp4",
    "encoder_version": 2,
    "format": [
      {
        "output": "mp4",
        "video_codec": "libx264",
        "audio_codec": "libfdk_aac",
        "resolution": 1080,
        "optimize_bitrate": 1,
        "vr_mode": 1,
        "destination": {
          "url": "s3://us-west.s3.qencode.com/yourbucket/flat_2d.mp4"
        }
      }
    ]
  }
}
```

## HLS / DASH — put `vr_mode` on each stream

For ABR, specify `vr_mode` on **each** `stream[]` entry (not only on the format object):

```json
{
  "query": {
    "source": "https://example.com/vr360_tb.mp4",
    "encoder_version": 2,
    "format": [
      {
        "output": "advanced_hls",
        "segment_duration": 6,
        "stream": [
          {
            "video_codec": "libx264",
            "audio_codec": "libfdk_aac",
            "resolution": 1080,
            "framerate": "30",
            "keyframe": "60",
            "optimize_bitrate": 1,
            "vr_mode": 1
          },
          {
            "video_codec": "libx264",
            "audio_codec": "libfdk_aac",
            "resolution": 720,
            "framerate": "30",
            "keyframe": "60",
            "optimize_bitrate": 1,
            "vr_mode": 1
          }
        ],
        "destination": { "url": "s3://us-west.s3.qencode.com/yourbucket/hls_flat" }
      }
    ]
  }
}
```

## Other output types

| Output type | Behavior |
|-------------|----------|
| Video (`mp4`, etc.) | Applies the v360 filter to the full video stream |
| HLS / DASH | Per stream — set `vr_mode` on each `stream[]` object |
| `thumbnail` / `thumbnails` | Extracts a flattened frame instead of a raw VR frame |
| Image | De-projected using the same VR aspect logic |
| `ai_detection` | Frames passed to AI detection are flattened first |

Example — flattened thumbnail:

```json
{
  "query": {
    "source": "https://example.com/vr_source.mp4",
    "encoder_version": 2,
    "format": [
      {
        "output": "thumbnail",
        "time": 0.1,
        "vr_mode": 1
      }
    ]
  }
}
```

## Source requirements

- Layout: side-by-side or top-bottom stereoscopic; aspect ratio (or inverted) between **1.8 and 2.2**
- Projection: equirectangular or fisheye
- Encoder: **version 2**

Very short clips, or a blank/black intro longer than ~120 s, can hurt detection accuracy (frames are sampled at fixed timestamps for a non-blank representative frame).

## Reading the result

Standard video / thumbnail job — flat 2D URLs in `videos[]` (or image URLs for thumbnails). Spot-check that the frame looks like a normal front-facing shot, not a dual-eye SBS/TB layout.

## Schema pointers

- `start_encode2.query.format[].vr_mode` — `1` auto-detect + flatten, `0` disable (default)
- For ABR: `start_encode2.query.format[].stream[].vr_mode`

See also: `qencode://recipe/vr_360` (inject immersive metadata — opposite intent), `qencode://docs/gotchas` §16, `qencode://docs/best-practices`.

## Gotchas

- **Wrong recipe trap:** "VR" / "360" / "VR180" in the user request does **not** always mean flatten. If they want YouTube VR / Quest immersive playback, use `qencode://recipe/vr_360` (`inject_360_metadata`). If they want flat 2D for normal players, use this recipe (`vr_mode: 1`).
- Do not combine `vr_mode: 1` with `inject_360_metadata` on the same output — one flattens; the other marks immersive content.
- Non-VR sources with `vr_mode: 1` are usually left unchanged (auto-detect finds nothing) — still prefer enabling only when the source is known/suspected VR.
- Always disclose 24-hour temp storage when `destination` is omitted.
