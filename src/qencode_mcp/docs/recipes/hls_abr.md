---
recipe: hls_abr
title: HLS adaptive bitrate (ABR) playlist
when_to_use: User wants HLS streaming output — a master `.m3u8` plus per-rendition variant playlists and segments — for browser/iOS playback or CDN delivery.
output_count: 1 (single advanced_hls output with multiple streams)
needs_destination: optional — omit and the HLS output goes to Qencode's 24-hour temp storage (warn the user; deleted ~24h after completion). Set a destination to keep the result (HLS produces many files). When set, the url is a folder prefix with no trailing slash. Never fabricate a destination.
---

# Recipe — HLS adaptive bitrate playlist

Produces a single master HLS playlist with multiple bitrate variants. For ABR, all per-rendition encoding params (`video_codec`, `audio_codec`, `resolution`, `framerate`, `keyframe`, `optimize_bitrate` or `quality`/`bitrate`, `audio_bitrate`) belong on each `stream[]` entry — the format level only carries packaging settings (`segment_duration`, `fmp4`, `separate_audio`, `playlist_name`) and the destination. This is the schema's documented rule, not a workaround.

## Inputs

- `source` — public URL of the input video.
- `streams` — list of resolution rungs. Defaults below.
- `destination` — **optional**. If omitted, the output lands in Qencode's 24-hour temp storage — tell the user (files are deleted ~24h after the job completes; temp storage is ephemeral, don't rely on it for anything you need to keep). Set a destination if you need to keep the result — HLS produces many files you usually want in a Qencode Media Storage bucket (the only destination this connector accepts). **Never fabricate a destination** — if you have no real bucket, either omit it (temp storage) or ask the user which Media Storage bucket to use. When set, the `url` must be a **folder** prefix **without a trailing `/`** (see below).

## Default ladder

| `resolution` | `audio_bitrate` |
|---|---|
| 1080 | 128 |
| 720  | 128 |
| 540  |  96 |
| 360  |  96 |

`framerate: "30"` + `keyframe: "60"` per stream + `segment_duration: 6` at format level → 2-second GOPs, 3 GOPs per segment, every segment starts on a keyframe.

## query JSON — Qencode-managed storage

```json
{
  "query": {
    "source": "https://example.com/input.mp4",
    "encoder_version": 2,
    "format": [
      {
        "output": "advanced_hls",
        "segment_duration": 6,
        "destination": {
          "url": "s3://us-west.s3.qencode.com/yourbucket/hls"
        },
        "stream": [
          {
            "video_codec": "libx264",
            "audio_codec": "libfdk_aac",
            "resolution": 1080,
            "framerate": "30",
            "keyframe": "60",
            "optimize_bitrate": 1,
            "audio_bitrate": 128
          },
          {
            "video_codec": "libx264",
            "audio_codec": "libfdk_aac",
            "resolution": 720,
            "framerate": "30",
            "keyframe": "60",
            "optimize_bitrate": 1,
            "audio_bitrate": 128
          },
          {
            "video_codec": "libx264",
            "audio_codec": "libfdk_aac",
            "resolution": 540,
            "framerate": "30",
            "keyframe": "60",
            "optimize_bitrate": 1,
            "audio_bitrate": 96
          },
          {
            "video_codec": "libx264",
            "audio_codec": "libfdk_aac",
            "resolution": 360,
            "framerate": "30",
            "keyframe": "60",
            "optimize_bitrate": 1,
            "audio_bitrate": 96
          }
        ]
      }
    ]
  }
}
```

The master playlist will be at `s3://.../hls/master.m3u8` (override with `playlist_name`). Variant playlists and segments live in subdirectories. Note the `destination.url` itself has **no trailing slash** (`.../hls`, not `.../hls/`) — a trailing slash is rejected at submit (see below).

## query JSON — no destination (24-hour temp storage)

`destination` is **optional**. Omit it entirely and the whole HLS output (master playlist, variant playlists, segments) lands in Qencode's 24-hour temp storage — good for quick previews and tests. **Tell the user** the files are deleted ~24h after the job completes (temp storage is ephemeral); if they need to keep the result, supply a real `destination` or ask them for a bucket. **Never fabricate a destination** to fill the gap.

```json
{
  "query": {
    "source": "https://example.com/input.mp4",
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
            "audio_bitrate": 128
          },
          {
            "video_codec": "libx264",
            "audio_codec": "libfdk_aac",
            "resolution": 720,
            "framerate": "30",
            "keyframe": "60",
            "optimize_bitrate": 1,
            "audio_bitrate": 128
          }
        ]
      }
    ]
  }
}
```

The download URLs for the master playlist and segments come back in the `/v1/status` response under `videos[]` (each with a `storage.expire` timestamp ~24h out). Verified on QA: this exact shape (no `destination`) completes and lands in temp storage.

## Other storage backends

This connector writes outputs only to Qencode Media Storage (or 24-hour temp storage); AWS, R2, B2, Azure, FTP/SFTP and presigned destinations are rejected. For fan-out across Media Storage locations or CDN cache headers, see **`qencode://docs/storage`**. The HLS recipe needs `url` to point at a **folder** prefix (a filename won't do) — but **without a trailing `/`**: the API rejects a `destination.url` ending in `/` at submit (opaque `error 19`; portal message *"Field destination URL: must not end with a slash '/'"*). Use `.../hls`, not `.../hls/`. That constraint is also covered in `qencode://docs/storage` and `qencode://docs/gotchas` §6a.

## Frame rate / keyframe alignment

If the source isn't 30fps, set `framerate` + `keyframe` consistently across every `stream[]` entry so `keyframe` divides `framerate × segment_duration` cleanly:

| Source | `framerate` | `keyframe` | `segment_duration` (format) |
|---|---|---|---|
| Most web video | "30" | "60" | 6 |
| Film | "24" | "48" | 6 |
| PAL broadcast | "25" | "50" | 6 |
| High-FPS sports | "60" | "60" | 6 |

Apply the chosen `framerate`/`keyframe` to **every** entry in the `stream[]` array — different values across rungs would make ABR switching unreliable.

> **Schema note:** the `stream` object's `attributes` array only enumerates `chunklist_name`. The authoritative source for what goes on stream is the format-level attribute *descriptions* — most read "For HLS or DASH output specify this parameter on stream object level." See `qencode://docs/best-practices` §7 for the full list.

## Customization notes

- **No destination**: omit `destination` and the HLS output lands in 24-hour temp storage — fine for quick previews/tests. Warn the user it is deleted ~24h after the job completes (temp storage is ephemeral, don't rely on it to keep anything).
- **fMP4 segments**: add `"fmp4": 1` to use `.m4s` segments instead of `.ts`. Required for low-latency HLS, recommended for CMAF.
- **Audio separation**: add `"separate_audio": 1` to split audio into separate renditions — required for multi-language audio tracks.
- **Single folder layout**: add `"single_folder": 1` to flatten all files into one directory.
- **DRM**: add a `cenc_drm` block for Widevine/PlayReady or `fps_drm` for Fairplay (recipe coming in M4).
- **Custom master filename**: `"playlist_name": "stream.m3u8"` overrides the default `master.m3u8`.
- **MPEG-DASH instead of HLS**: use the same ladder shape but set `"output": "advanced_dash"` (not `advanced_hls`). Per-rendition `stream[]` params and format-level packaging (`segment_duration`, `destination`, etc.) are identical. The `encode_dash_abr` MCP prompt applies this swap automatically. DASH master/segment filenames differ from HLS — see `qencode://schema/digest` for `advanced_dash`-specific attributes.
- **Fixed bitrate ladder**: drop `optimize_bitrate` from each stream and add `"bitrate": <kbps>` instead. (Per-title supersedes both `quality` and `bitrate` when enabled.)
- **Fixed CRF (no per-title)**: drop `optimize_bitrate` from each stream and add `"quality": <CRF>` instead.
- **Bounded per-title CRF**: add `min_crf` / `max_crf` / `adjust_crf` next to `optimize_bitrate` on each stream entry when you need quality floor/ceiling — see `qencode://recipe/per_title_encoding` for details.

## Schema pointers

Read in `qencode://schema/digest`:
- `start_encode2.query.format[].stream` — per-rendition options (digest only lists `chunklist_name`; for ABR, also put `video_codec`, `audio_codec`, `resolution`/`width`/`height`/`size`, `framerate`, `keyframe`, `quality`/`bitrate`, `audio_bitrate`, `rotate`, `aspect_ratio`, `two_pass` here — see `qencode://docs/best-practices` §7)
- `start_encode2.query.format[].segment_duration` — segment length in seconds (stays at format level)
- `start_encode2.query.format[].fmp4` — fMP4/CMAF toggle
- `start_encode2.query.format[].separate_audio` — split audio

See also: `qencode://docs/best-practices` (§1, §2, §3, §4, §5, §6, §7) and `qencode://docs/storage`.

## Gotchas

- **`stream[]` is required.** `{"output": "advanced_hls"}` with no `stream` array is rejected at submit (opaque error 19; portal: *"Stream object should be specified for HLS or DASH output."*). Do not copy an MP4 format entry and swap the `output` string. See `qencode://docs/gotchas` §17.
- HLS output does **not** require `destination` — omit it and the master playlist + segments land in 24-hour temp storage (warn the user; deleted ~24h after completion). Set a `destination` if you need to keep the result so segment URLs stay stable. Verified on QA: an `advanced_hls` job with no `destination` completes and lands in temp storage.
- Use `output: "advanced_hls"` (modern packager), not the legacy `"hls"`.
- Remember the double-wrapped `query` envelope (see `qencode://docs/gotchas` §1).
