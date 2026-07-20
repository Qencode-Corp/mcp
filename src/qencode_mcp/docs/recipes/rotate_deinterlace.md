---
recipe: rotate_deinterlace
title: Rotate video or deinterlace interlaced content
when_to_use: User needs to fix orientation (90°/180°/270° rotation) or deinterlace legacy interlaced footage before delivery.
output_count: 1
needs_destination: optional (defaults to 24-hour temp storage — warn the user)
---

# Recipe — Rotate and deinterlace

## Rotate (90°, 180°, 270°)

```json
{
  "query": {
    "source": "https://example.com/sideways.mp4",
    "encoder_version": 2,
    "format": [
      {
        "output": "mp4",
        "video_codec": "libx264",
        "audio_codec": "libfdk_aac",
        "resolution": 720,
        "optimize_bitrate": 1,
        "rotate": 90,
        "destination": {
          "url": "s3://us-west.s3.qencode.com/yourbucket/rotated.mp4"
        }
      }
    ]
  }
}
```

`rotate` accepts **90**, **180**, or **270** (degrees clockwise).

For **HLS/DASH ABR**, put `rotate` on each **`stream[]`** entry, not on the format object:

```json
{
  "output": "advanced_hls",
  "segment_duration": 6,
  "stream": [
    {
      "video_codec": "libx264",
      "audio_codec": "libfdk_aac",
      "resolution": 720,
      "framerate": "30",
      "keyframe": "60",
      "optimize_bitrate": 1,
      "rotate": 90
    }
  ],
  "destination": { "url": "s3://us-west.s3.qencode.com/yourbucket/hls" }
}
```

## Deinterlace

Use on **interlaced source only** — unnecessary on progressive content and adds encode cost.

```json
{
  "query": {
    "source": "https://example.com/interlaced.m2ts",
    "encoder_version": 2,
    "format": [
      {
        "output": "mp4",
        "video_codec": "libx264",
        "audio_codec": "libfdk_aac",
        "resolution": 720,
        "optimize_bitrate": 1,
        "deinterlace": 1,
        "destination": {
          "url": "s3://us-west.s3.qencode.com/yourbucket/deinterlaced.mp4"
        }
      }
    ]
  }
}
```

`deinterlace` — **0** (off, default) or **1–4** (deinterlace mode; higher modes use stronger filtering). The committed schema digest may still document `0/1` only — regenerate via `build_assets.py` when upstream `transcoding.json` is updated.

## Combine rotate + deinterlace

Both can sit on the same format entry when needed:

```json
{
  "output": "mp4",
  "video_codec": "libx264",
  "audio_codec": "libfdk_aac",
  "resolution": 720,
  "optimize_bitrate": 1,
  "rotate": 180,
  "deinterlace": 2,
  "destination": { "url": "s3://us-west.s3.qencode.com/yourbucket/fixed.mp4" }
}
```

## Reading the result

Standard video job — output in `videos[]`.

## Schema pointers

- `start_encode2.query.format[].rotate` — 90, 180, 270
- `start_encode2.query.format[].deinterlace` — 0 or 1–4

See also: `qencode://recipe/hls_abr` (rotate on `stream[]`) and `qencode://docs/best-practices`.

## Gotchas

- Don't deinterlace progressive sources — wastes CPU with no benefit.
- Rotation changes effective display dimensions; `resolution` still refers to the smaller side after rotation logic is applied upstream.
