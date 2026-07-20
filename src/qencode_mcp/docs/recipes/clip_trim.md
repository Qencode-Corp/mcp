---
recipe: clip_trim
title: Trim a clip with start_time and duration
when_to_use: User wants only a segment of the source — cut a highlight, skip intro/outro, or reduce processing cost on a long file.
output_count: 1+
needs_destination: optional (defaults to 24-hour temp storage — warn the user)
---

# Recipe — Clip trim

Use `start_time` (seconds from the beginning) and `duration` (length in seconds) on any format entry to process only a segment. Works on video outputs (`mp4`, HLS, …), audio outputs (`mp3`, `m4a`, …), thumbnails, STT, and VMAF.

## Trim to MP4

```json
{
  "query": {
    "source": "https://example.com/long_video.mp4",
    "encoder_version": 2,
    "format": [
      {
        "output": "mp4",
        "video_codec": "libx264",
        "audio_codec": "libfdk_aac",
        "resolution": 720,
        "optimize_bitrate": 1,
        "start_time": 60.0,
        "duration": 30.0,
        "destination": {
          "url": "s3://us-west.s3.qencode.com/yourbucket/clip.mp4"
        }
      }
    ]
  }
}
```

This encodes seconds 60–90 of the source.

## Trim + thumbnail in one job

```json
{
  "query": {
    "source": "https://example.com/long_video.mp4",
    "encoder_version": 2,
    "format": [
      {
        "output": "mp4",
        "video_codec": "libx264",
        "audio_codec": "libfdk_aac",
        "resolution": 720,
        "optimize_bitrate": 1,
        "start_time": 120.0,
        "duration": 45.0,
        "destination": { "url": "s3://us-west.s3.qencode.com/yourbucket/clip.mp4" }
      },
      {
        "output": "thumbnail",
        "start_time": 130.0,
        "duration": 1.0,
        "resolution": 720,
        "destination": { "url": "s3://us-west.s3.qencode.com/yourbucket/poster.jpg" }
      }
    ]
  }
}
```

Each format entry has its own `start_time` / `duration` window.

## Reading the result

Standard job — `videos[]`, `images[]`, or `audios[]` in status depending on output type.

## Schema pointers

- `start_encode2.query.format[].start_time` — offset in seconds
- `start_encode2.query.format[].duration` — clip length in seconds

See also: `qencode://recipe/stitching` (multi-source concatenation — different use case) and `qencode://docs/best-practices`.

## Gotchas

- `start_time` + `duration` are in **seconds**, not frames. For frame-accurate thumbnail grabs use `frame_number` on `thumbnail` output instead.
- Trimming does not change the output filename — name your destination explicitly if you store many clips.
- For stitching multiple sources, use `stitch[]` instead (`qencode://recipe/stitching`).
