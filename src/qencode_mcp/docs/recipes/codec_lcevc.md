---
recipe: codec_lcevc
title: LCEVC enhancement (lcevc_h264 / lcevc_hevc)
when_to_use: User wants MPEG-5 Part 2 LCEVC (V-Nova) — a low-bitrate enhancement layer on top of H.264 or HEVC. Not AV1 (`libsvtav1`) and not a new `output` type.
output_count: 1 video format block
needs_destination: optional (defaults to 24-hour temp storage — warn the user)
based_on: content/tutorials/transcoding/lcevc.md
---

# Recipe — LCEVC

LCEVC adds an enhancement layer on a base codec. In Qencode you select it with `video_codec`: `lcevc_h264` or `lcevc_hevc`. Fine-tuning lives on `video_codec_parameters`. **Requires `encoder_version: 2`.**

Playback needs an LCEVC-capable player; a player without LCEVC support plays the base layer only.

## Minimal MP4

```json
{
  "query": {
    "source": "https://example.com/input.mp4",
    "encoder_version": 2,
    "format": [
      {
        "output": "mp4",
        "height": 1080,
        "video_codec": "lcevc_h264",
        "audio_codec": "libfdk_aac",
        "video_codec_parameters": {
          "lcevc_tune": "vmaf"
        }
      }
    ]
  }
}
```

Use `lcevc_hevc` the same way for an HEVC base layer. Prefer `height` / `width` here (tutorial shape) over `resolution` alone.

The public tutorial prose mentions “set stitch to 2”. **Ignore that** — `stitch` is the multi-source concat array. Follow the request example: `encoder_version: 2` and no `stitch` field.

## `video_codec_parameters` (optional)

All of these are LCEVC-only attributes on `video_codec_parameters`:

- `lcevc_tune` — `vq` (default, visual quality), `vmaf`, `vmaf_neg`, `psnr`, `ssim`, `animation`
- `scaling_mode_level0`
- `dc_dithering_type`, `dc_dithering_strength`, `dc_dithering_qp_start`, `dc_dithering_qp_saturate`
- `m_ad_mode`, `m_hf_strength`, `m_lf_strength`

Leave them off unless the user asks to tune. Default `lcevc_tune` is `vq`; the example uses `vmaf` when the user cares about VMAF.

LCEVC codecs do **not** use per-title `optimize_bitrate` the way libx264 does — do not copy the MP4 ladder’s `optimize_bitrate: 1` onto an LCEVC format unless you have confirmed it for that job.

## Schema pointers

- `start_encode2.query.format[].video_codec` — `lcevc_h264` or `lcevc_hevc`
- `start_encode2.query.format[].video_codec_parameters.lcevc_tune` (and sibling LCEVC params)
- `start_encode2.query.encoder_version` — must be `2`

See also: `qencode://recipe/codec_av1` (different codec), `qencode://schema/digest`.

## Gotchas

- Encoder **v2** only. Submitting LCEVC on v1 fails.
- This is a **codec**, not an `output`. Keep `output: "mp4"` (or HLS/DASH with the codec on each `stream[]`).
- Do not invent a `stitch: 2` field from the tutorial sentence — that would turn the job into a stitch job.
- Disclose 24-hour temp storage when `destination` is omitted.
