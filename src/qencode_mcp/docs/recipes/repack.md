---
recipe: repack
title: Repack / remux without re-encoding
when_to_use: User wants to change container only (MKV→MP4, MOV→MP4, …) with no quality loss. Not a transcode — no codec/resolution/bitrate changes.
output_count: 1 format block
needs_destination: optional (defaults to 24-hour temp storage — warn the user)
---

# Recipe — Repack (transmux)

`output: "repack"` copies streams into a new container. No `video_codec` / `audio_codec` / `quality` / `bitrate` / `resolution`.

```json
{
  "query": {
    "source": "https://example.com/input.mkv",
    "encoder_version": 2,
    "format": [
      {
        "output": "repack",
        "container": "mp4"
      }
    ]
  }
}
```

`container`: `mp4`, `mov`, `mkv`, or `ts`. Source codecs must be legal in the target (MP4/MOV: H.264/H.265 + AAC; TS: H.264 + AAC/MP3). If they are not, fall back to a real transcode (`qencode://recipe/mp4_ladder`).

See `qencode://docs/best-practices` §10. Disclose 24-hour temp storage when `destination` is omitted.
