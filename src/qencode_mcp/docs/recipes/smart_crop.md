---
recipe: smart_crop
title: Smart Cropping — subject-aware reframing
when_to_use: User wants to convert a landscape video to a different aspect ratio (9:16, 1:1, 4:5, …) while keeping the main subject in frame. Not a static crop (`resize_mode: "crop"`) and not Smart Thumbnails.
output_count: 1 video format block
needs_destination: optional (defaults to 24-hour temp storage — warn the user)
based_on: content/tutorials/transcoding/smart-cropping.md
---

# Recipe — Smart Cropping

Smart Cropping tracks subjects across the clip and re-encodes at a target `aspect_ratio`. **Encoder version 2 only.** Supported outputs: `mp4`, `advanced_hls`, `advanced_dash`.

This is **not** `resize_mode: "crop"` (static crop) and **not** `qencode://recipe/smart_thumbnail` (AI still-image pick).

## Minimal MP4 (9:16)

```json
{
  "query": {
    "encoder_version": 2,
    "source": "https://example.com/input.mp4",
    "format": [
      {
        "output": "mp4",
        "video_codec": "libx264",
        "audio_codec": "libfdk_aac",
        "aspect_ratio": "9:16",
        "smart_crop": 1,
        "smart_crop_mode": "responsive",
        "smart_crop_method": "adaptive",
        "optimize_bitrate": 1
      }
    ]
  }
}
```

`aspect_ratio` uses `width:height` (e.g. `"9:16"`, `"1:1"`, `"4:5"`). Default when omitted with smart crop on is `"9:16"`.

## Camera mode (`smart_crop_mode`)

How fast the crop window follows subjects. Default `responsive`.

| Value | When to use |
|-------|-------------|
| `stable` | Interviews, talking heads — camera barely moves |
| `balanced` | Vlogs, general content |
| `responsive` | Action, sports, multi-subject (default) |

## Tracking method (`smart_crop_method`)

Which subject the crop prefers. Default `adaptive`.

| Value | Behavior |
|-------|----------|
| `adaptive` | Picks the best strategy per frame (good default / batch) |
| `single_object` | Largest person only |
| `talking_person` | Speaker (mouth movement); falls back to largest person |
| `max_weight` | Keep as many subjects in frame as possible |
| `max_movement` | Fastest-moving subjects (sports / dance) |
| `gravity` | Weighted center of mass of all detections |

## HLS / DASH

Put `smart_crop`, `smart_crop_mode`, `smart_crop_method`, and `aspect_ratio` on the **format** object. Per-rendition encode params stay on each `stream[]` entry.

```json
{
  "output": "advanced_hls",
  "segment_duration": 6,
  "aspect_ratio": "9:16",
  "smart_crop": 1,
  "smart_crop_mode": "responsive",
  "smart_crop_method": "adaptive",
  "stream": [
    {
      "video_codec": "libx264",
      "audio_codec": "libfdk_aac",
      "resolution": 1080,
      "framerate": "30",
      "keyframe": "60",
      "optimize_bitrate": 1,
      "audio_bitrate": 128
    }
  ]
}
```

## Schema pointers

- `start_encode2.query.format[].smart_crop` — `1` enable, `0` disable
- `start_encode2.query.format[].aspect_ratio` — `"width:height"`
- `start_encode2.query.format[].smart_crop_mode` / `.smart_crop_method`

See also: `qencode://docs/gotchas` §19, `qencode://recipe/smart_thumbnail`.

## Gotchas

- Encoder **v2** only. `mp4` / `advanced_hls` / `advanced_dash` only.
- Always set `aspect_ratio` as `"W:H"`, not a pixel size.
- Do not use `resize_mode: "crop"` instead of `smart_crop: 1`.
- Disclose 24-hour temp storage when `destination` is omitted.
