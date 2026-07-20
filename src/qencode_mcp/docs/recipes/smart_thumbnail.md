---
recipe: smart_thumbnail
title: AI smart thumbnail — auto-pick the best poster frame(s)
when_to_use: User wants a compelling poster/thumbnail without manually scrubbing — better than a fixed `time: 0.5` grab for feeds and click-through.
output_count: 1
needs_destination: optional (folder; defaults to 24-hour temp storage — warn the user)
based_on: content/tutorials/transcoding/smart-thumbnails.md
---

# Recipe — Smart thumbnail

Uses a two-stage AI pipeline to pick the most visually compelling frame(s) from the video. Prefer this over `output: "thumbnail"` with a fixed `time` when the user asks for "best poster" or "pick a good thumbnail".

> For fixed-time or interval grabs, see `qencode://recipe/thumbnails`.

## Single best thumbnail

`image_format` defaults to **`png`** — omit it unless the user asks for JPEG.
Do not set `image_format: "jpg"` (or `quality`) by default; only switch to JPEG
when the user wants smaller files.

```json
{
  "query": {
    "source": "https://example.com/input.mp4",
    "encoder_version": 2,
    "format": [
      {
        "output": "smart_thumbnail",
        "width": 1280,
        "height": 720,
        "total": 1,
        "destination": {
          "url": "s3://us-west.s3.qencode.com/yourbucket/posters"
        }
      }
    ]
  }
}
```

To get JPEG instead (smaller files), set `image_format` + `quality` explicitly:

```json
{
  "output": "smart_thumbnail",
  "width": 1280,
  "height": 720,
  "total": 1,
  "image_format": "jpg",
  "quality": 95,
  "destination": { "url": "s3://us-west.s3.qencode.com/yourbucket/posters" }
}
```

## Top N candidates

Set `total` > 1 to get multiple ranked options (e.g. let the user pick):

```json
{
  "output": "smart_thumbnail",
  "width": 1920,
  "height": 1080,
  "total": 5,
  "destination": { "url": "s3://us-west.s3.qencode.com/yourbucket/posters" }
}
```

## Combine with a transcode

Smart thumbnails run in parallel with video outputs in the same job:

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
        "resolution": 720,
        "optimize_bitrate": 1,
        "destination": { "url": "s3://us-west.s3.qencode.com/yourbucket/video.mp4" }
      },
      {
        "output": "smart_thumbnail",
        "width": 1280,
        "height": 720,
        "total": 3,
        "destination": { "url": "s3://us-west.s3.qencode.com/yourbucket/posters" }
      }
    ]
  }
}
```

## Reading the result

After completion, check `images[]` on `/v1/status` for output URLs. Multiple files when `total` > 1.

## Customization notes

- **`width` / `height`** — target dimensions (unlike `thumbnail` which often uses `resolution` as smaller side).
- **`image_format`**: `png` or `jpg` only — **defaults to `png`**. `webp` is **not**
  supported. Leave it unset (png) unless the user asks for JPEG.
- **`quality`** (1–100) — applies **only** when `image_format: "jpg"`; ignored for png.
- **`total`** — number of smart picks to emit.

## Schema pointers

Fields (regenerate `schema-digest` when upstream adds them):
- `output`: `smart_thumbnail`
- `width`, `height`, `total`, `image_format`, `quality`

See also: `qencode://recipe/thumbnails` and `qencode://docs/storage`.

## Gotchas

- **`encoder_version: 2` is required** — without it the API returns the misleading error `Bad output format 'smart_thumbnail'`. `transcode_video` injects v2 automatically; `start_encode2_raw` must include it in the query.
- `smart_thumbnail` ≠ `thumbnail` / `thumbnails` — different output type and sizing params.
- AI selection adds job cost vs a free frame grab at `time: 0.5`.
- Use a **folder** destination (folder prefix, no trailing `/`) when `total` > 1.
