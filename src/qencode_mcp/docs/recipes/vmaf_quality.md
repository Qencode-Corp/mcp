---
recipe: vmaf_quality
title: VMAF quality score — compare original vs encoded video
when_to_use: User wants an objective quality metric (VMAF score) between a reference source and a distorted/encoded version — QA after transcoding, codec comparison, or bitrate tuning.
output_count: 1
needs_destination: recommended (JSON file path including filename)
based_on: content/tutorials/transcoding/get-video-quality-metrics.md
---

# Recipe — VMAF quality check

Compares a **reference** video (`source`) against a **distorted** video (`distorted` URL) and writes VMAF statistics to a JSON file. Use this after an encode to quantify quality loss, or to compare two renditions.

> **Important:** `vmaf` output requires `encoder_version: 1` at the top of `query`. This is the documented exception to the project's default of encoder version 2.

## Basic VMAF comparison

```json
{
  "query": {
    "source": "https://example.com/original.mp4",
    "encoder_version": 1,
    "format": [
      {
        "output": "vmaf",
        "distorted": "https://example.com/encoded.mp4",
        "destination": {
          "url": "s3://us-west.s3.qencode.com/yourbucket/vmaf_result.json"
        }
      }
    ]
  }
}
```

`source` is the reference (original). `distorted` is the encoded or degraded version to score against it.

`destination.url` must be a **full file path** including filename and extension (not a folder).

## Limit analysis to a clip

```json
{
  "output": "vmaf",
  "distorted": "https://example.com/encoded.mp4",
  "start_time": 10.0,
  "duration": 30.0,
  "destination": {
    "url": "s3://us-west.s3.qencode.com/yourbucket/vmaf_clip.json"
  }
}
```

## Speed up with frame skipping

```json
{
  "output": "vmaf",
  "distorted": "https://example.com/encoded.mp4",
  "nframes": 5,
  "vmaf_model": "vmaf_v0.6.1",
  "destination": {
    "url": "s3://us-west.s3.qencode.com/yourbucket/vmaf_fast.json"
  }
}
```

`nframes` — analyze every N-th frame (faster, less precise). `vmaf_model` options include `vmaf_v0.6.1`, `vmaf_v0.6.1neg`, `vmaf_4k_v0.6.1`, `vmaf_4k_v0.6.1neg`.

## Different-length clips

When reference and distorted differ in length, set `shortest: 1` to stop at the shorter clip's last frame:

```json
{
  "output": "vmaf",
  "distorted": "https://example.com/encoded.mp4",
  "shortest": 1,
  "destination": {
    "url": "s3://us-west.s3.qencode.com/yourbucket/vmaf.json"
  }
}
```

## Reading the result

After the job completes, read the JSON with `fetch_job_result` (pass the file URL
from `texts[]`, or from your `destination`) and use its `result_json`. Give the
user BOTH the file URL and a summary of the scores. The file
contains per-frame and aggregate VMAF scores. Higher VMAF (closer to 100) means
better perceptual quality vs the reference. Use `fetch_job_result` rather than a
generic web fetch — it reads the file server-side, past storage fetch barriers;
for an `s3://` URL call `get_download_url` first.

## Schema pointers

Read in `qencode://schema/digest`:
- `start_encode2.query.format[].output` — `vmaf`
- `start_encode2.query.format[].distorted` — encoded video URL
- `start_encode2.query.format[].vmaf_model`, `.nframes`, `.shortest`
- `start_encode2.query.format[].start_time`, `.duration` — clip bounds

See also: `qencode://docs/best-practices` (§1 — encoder_version 1 exception) and `qencode://docs/storage`.

## Gotchas

- **`encoder_version: 1` is required** for VMAF jobs — do not use 2.
- `destination.url` is a **file path**, not a folder (unlike STT or thumbnails).
- Both `source` and `distorted` must be reachable URLs Qencode can fetch. For Media Storage objects copy `cdn_url` (public) or `destination_url` (private) for **both**.
