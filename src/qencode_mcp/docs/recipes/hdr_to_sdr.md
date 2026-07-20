---
recipe: hdr_to_sdr
title: HDR to SDR tone mapping
when_to_use: User has HDR source (HLG, PQ/HDR10) and needs an SDR deliverable for players or platforms that don't handle HDR.
output_count: 1
needs_destination: optional (defaults to 24-hour temp storage — warn the user)
---

# Recipe — HDR to SDR

Set `hdr_to_sdr: 1` on a video format entry to enable HDR→SDR conversion during transcode.

## MP4 SDR from HDR source

```json
{
  "query": {
    "source": "https://example.com/hdr_source.mp4",
    "encoder_version": 2,
    "format": [
      {
        "output": "mp4",
        "video_codec": "libx264",
        "audio_codec": "libfdk_aac",
        "resolution": 1080,
        "optimize_bitrate": 1,
        "hdr_to_sdr": 1,
        "destination": {
          "url": "s3://us-west.s3.qencode.com/yourbucket/sdr.mp4"
        }
      }
    ]
  }
}
```

## HLS ladder with HDR→SDR

Apply on the format block; per-rendition params stay on `stream[]`:

```json
{
  "query": {
    "source": "https://example.com/hdr_source.mp4",
    "encoder_version": 2,
    "format": [
      {
        "output": "advanced_hls",
        "segment_duration": 6,
        "hdr_to_sdr": 1,
        "stream": [
          {
            "video_codec": "libx264",
            "audio_codec": "libfdk_aac",
            "resolution": 1080,
            "framerate": "30",
            "keyframe": "60",
            "optimize_bitrate": 1
          },
          {
            "video_codec": "libx264",
            "audio_codec": "libfdk_aac",
            "resolution": 720,
            "framerate": "30",
            "keyframe": "60",
            "optimize_bitrate": 1
          }
        ],
        "destination": { "url": "s3://us-west.s3.qencode.com/yourbucket/hls_sdr" }
      }
    ]
  }
}
```

## Reading the result

Standard video job — SDR output URLs in `videos[]`.

## Schema pointers

- `start_encode2.query.format[].hdr_to_sdr` — `1` to enable, `0` (default) to disable

See also: `qencode://docs/best-practices` and `qencode://recipe/hls_abr`.

## Gotchas

- Only enable when the **source is actually HDR** — on SDR sources this flag is unnecessary.
- Tone mapping is subjective; spot-check brightness and skin tones on a short clip before batch runs.
- For archival, keep the HDR master separately — SDR is a delivery derivative.
