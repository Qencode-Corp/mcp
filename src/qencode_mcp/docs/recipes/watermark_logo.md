---
recipe: watermark_logo
title: Watermark / logo overlay on video
when_to_use: User wants a static or timed logo/watermark burned into a video output — branding, copyright notice, dynamic lower-third, or animated HTML overlay.
output_count: 1 (logo applies to one video format block)
needs_destination: optional (defaults to 24-hour temp storage — warn the user)
---

# Recipe — Watermark / logo

Add a PNG/JPEG logo image or an animated HTML page on top of any video output (`mp4`, `advanced_hls`, etc.) using the `logo` object on the format entry.

## Static logo (full duration)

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
        "logo": {
          "source": "https://example.com/logo.png",
          "x": 20,
          "y": 20,
          "opacity": 0.8
        },
        "destination": {
          "url": "s3://us-west.s3.qencode.com/yourbucket/watermarked.mp4"
        }
      }
    ]
  }
}
```

`x` / `y` — pixel offset. **Positive** values are measured from the top-left
corner (`x` from the left edge, `y` from the top edge). **Negative** values flip
the anchor to the opposite edge: a negative `x` is measured from the **right**
edge, a negative `y` from the **bottom** edge. This is the correct, deterministic
way to pin a logo to a corner without knowing the output resolution. **`x` and `y`
are required** unless `position` is used instead.

`opacity` — 0.0 (transparent) to 1.0 (opaque).

### Corner placement cheat-sheet (20 px margin)

| Corner | `x` | `y` |
|--------|-----|-----|
| Top-left | `20` | `20` |
| Top-right | `-20` | `20` |
| Bottom-left | `20` | `-20` |
| **Bottom-right** | `-20` | `-20` |

> Do **not** compute an absolute coordinate like `x = video_width - logo_width - 20`
> for a corner — you usually don't know the true logo dimensions or the final
> output resolution, and an over-estimate pushes the logo off-screen. Use the
> signed offsets above instead.

## Positioning with `position` (alternative to x/y)

Instead of `x`/`y`, use `position` to anchor the overlay to a named point in the frame. `position` and `x`/`y` are mutually exclusive — use one or the other.

```json
{
  "logo": {
    "source": "https://example.com/logo.png",
    "width": 200,
    "height": 80,
    "position": {
      "align": "bottom_right",
      "margin_x": 20,
      "margin_y": 20
    }
  }
}
```

`position.align` — anchor point. Two-letter shorthand or full name:

| Shorthand | Full name |
|-----------|-----------|
| `tl` | `top_left` |
| `tc` | `top_center` |
| `tr` | `top_right` |
| `cl` | `center_left` |
| `cc` | `center` |
| `cr` | `center_right` |
| `bl` | `bottom_left` |
| `bc` | `bottom_center` |
| `br` | `bottom_right` |

`margin_x` — horizontal inset in pixels; applied only when anchored to a left or right edge (ignored when horizontally centered). Default 0.

`margin_y` — vertical inset in pixels; applied only when anchored to a top or bottom edge (ignored when vertically centered). Default 0.

## Timed logo (appears for a segment)

```json
{
  "output": "mp4",
  "video_codec": "libx264",
  "audio_codec": "libfdk_aac",
  "resolution": 720,
  "optimize_bitrate": 1,
  "logo": {
    "source": "https://example.com/sponsor.png",
    "x": 40,
    "y": 40,
    "opacity": 1.0,
    "start_time": 5.0,
    "duration": 10.0
  },
  "destination": {
    "url": "s3://us-west.s3.qencode.com/yourbucket/watermarked.mp4"
  }
}
```

`start_time` and `duration` (seconds) control when the logo or HTML overlay is visible.

## HTML overlay

`source` also accepts an HTML page URL. Qencode renders the page (including CSS animations) as a transparent overlay and burns it into the video. Use this for animated lower-thirds, tickers, styled captions, scoreboards, or any graphic that a static image cannot represent.

Specify `width` and `height` to set the render viewport in pixels (max 3840×2160). If omitted, the output video dimensions are used as the default viewport.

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
        "logo": {
          "source": "https://example.com/overlay.html",
          "x": 20,
          "y": 20,
          "width": 320,
          "height": 200,
          "start_time": 1.0,
          "duration": 5.0
        },
        "destination": {
          "url": "s3://us-west.s3.qencode.com/yourbucket/watermarked.mp4"
        }
      }
    ]
  }
}
```

## Multiple logos

`logo` accepts an **array** of objects — stack several overlays on one output:

```json
{
  "logo": [
    { "source": "https://example.com/brand.png", "x": 10, "y": 10, "opacity": 0.9 },
    { "source": "https://example.com/badge.png", "x": 10, "y": 80, "opacity": 1.0 }
  ]
}
```

## Reading the result

Standard video job — after completion, output URL appears in `videos[]` on `/v1/status` (or use detailed master status for per-rendition URLs).

## Schema pointers

- `start_encode2.query.format[].logo` — object or array
- `start_encode2.query.format[].logo.source` — image URL (PNG/JPEG) or HTML page URL
- `.x`, `.y` — required unless `position` is used
- `.width`, `.height` — optional render size in pixels (recommended for HTML overlays; max 3840×2160)
- `.opacity`, `.start_time`, `.duration`
- `.position.align`, `.position.margin_x`, `.position.margin_y` — alternative to x/y

See also: `qencode://docs/best-practices` (§1, §2, §6) and `qencode://docs/storage`.

## Gotchas

- `source` accepts a PNG/JPEG image URL **or** an HTML page URL for animated overlays. For a Media Storage asset copy `cdn_url` (public) or `destination_url` (private) — same rule as the video `source`.
- `x` / `y` are **required** when `position` is not specified. Use `position` as an alternative for named anchor placement.
- For corner placement use **negative `x` / `y`** (right / bottom anchored), not a
  hand-computed absolute coordinate — see the cheat-sheet above.
- **The logo image is NOT auto-scaled.** It is composited at its native pixel
  size. A logo wider/taller than the target output (e.g. a 1024 px PNG on a
  640×360 render) will overflow or get clipped regardless of `x` / `y`. Pick or
  pre-resize an image that is small relative to the output resolution (a common
  rule of thumb is ≤ 20–25 % of the frame width). For HTML overlays, always set `width` and `height` explicitly to control the render viewport.
- For HLS/DASH, put `logo` on the format block (same level as `stream[]`), not inside individual stream entries unless your packaging workflow requires otherwise. Provide a differently sized image per rendition resolution.
- Large opaque logos over important content hurt VMAF scores — test placement on a short clip first.
