---
recipe: ai_upscaling
title: AI Upscaling
when_to_use: User wants to increase video resolution with AI (not plain resize) — more detail/clarity than standard upscaling. Modes standard / premium / max.
output_count: 1
needs_destination: optional (defaults to 24-hour temp storage — warn the user)
based_on: https://docs-qa.qencode.com/tutorials/transcoding/ai-upscaling/
---

# Recipe — AI Upscaling

AI Upscaling reconstructs the frame at a higher target resolution using an AI model, then continues through the normal encode pipeline. This is **not** the legacy query-level `upscale` flag (plain resize).

**Requires `encoder_version: 2`.** Supported outputs only: `mp4`, `advanced_hls`, `advanced_dash`.

## Minimal MP4 request

Set `ai_upscale: 1` on the format object with target `width` and/or `height` (at least one required). Optional `ai_upscale_mode` selects the quality tier (default `standard`).

```json
{
  "query": {
    "source": "https://example.com/input.mp4",
    "encoder_version": 2,
    "format": [
      {
        "output": "mp4",
        "video_codec": "libx264",
        "audio_codec": "libfdk_aac",
        "ai_upscale": 1,
        "ai_upscale_mode": "standard",
        "width": 3840,
        "height": 2160,
        "optimize_bitrate": 1,
        "destination": {
          "url": "s3://us-west.s3.qencode.com/yourbucket/upscaled_4k.mp4"
        }
      }
    ]
  }
}
```

Do **not** substitute `resolution` for `width`/`height` here — AI Upscaling validation expects explicit width and/or height.

## HLS / DASH

Put `ai_upscale`, `ai_upscale_mode`, and target dimensions on the **format** object (same as MP4). Per-rendition encode params stay on each `stream[]` entry.

```json
{
  "query": {
    "source": "https://example.com/input.mp4",
    "encoder_version": 2,
    "format": [
      {
        "output": "advanced_hls",
        "segment_duration": 6,
        "ai_upscale": 1,
        "ai_upscale_mode": "standard",
        "width": 3840,
        "height": 2160,
        "stream": [
          {
            "video_codec": "libx264",
            "audio_codec": "libfdk_aac",
            "resolution": 2160,
            "framerate": "30",
            "keyframe": "60",
            "optimize_bitrate": 1,
            "audio_bitrate": 128
          },
          {
            "video_codec": "libx264",
            "audio_codec": "libfdk_aac",
            "resolution": 1080,
            "framerate": "30",
            "keyframe": "60",
            "optimize_bitrate": 1,
            "audio_bitrate": 128
          }
        ],
        "destination": { "url": "s3://us-west.s3.qencode.com/yourbucket/hls_upscaled" }
      }
    ]
  }
}
```

## Quality modes

| Mode | When to use | Resolution limit |
|---|---|---|
| `standard` (default) | General-purpose, fastest | Longest side ≤ **16384** px |
| `premium` | Low-light / noisy footage | Longest side ≤ **16384** px |
| `max` | Highest quality, slowest | Total pixels ≤ **14,745,600** (~4K) |

Exceeding the mode limit fails validation (often at submit). Prefer a lower target size or a different mode.

## Parameters

| Parameter | Where | Notes |
|---|---|---|
| `ai_upscale` | `format[]` | `1` enable, `0` disable (default) |
| `ai_upscale_mode` | `format[]` | `standard` \| `premium` \| `max` |
| `width` / `height` | `format[]` | At least one required when `ai_upscale: 1` |

## Schema pointers

- `start_encode2.query.format[].ai_upscale`
- `start_encode2.query.format[].ai_upscale_mode`
- Do **not** use `start_encode2.query.upscale` for this feature (legacy plain resize)

See also: `qencode://docs/gotchas` §14, `qencode://docs/best-practices` §2.

## Gotchas

- Encoder **v2 only** — omit `encoder_version: 2` on `start_encode2_raw` and the job will fail.
- Outputs other than `mp4` / `advanced_hls` / `advanced_dash` are rejected.
- `query.upscale` ≠ `format[].ai_upscale` — different features.
- AI Upscaling is slower and more expensive than plain resize; default to `standard` unless the user asks for `premium` or `max`.
- Without `destination`, output lands in **24-hour temp storage** — disclose that to the user.
