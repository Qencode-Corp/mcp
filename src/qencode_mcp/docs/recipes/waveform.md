---
recipe: waveform
title: Waveform — audio peak data for player visualizations
when_to_use: User wants to generate a waveform visualization (audio peak min/max data) from a video or audio file, compatible with BBC audiowaveform, peaks.js, or waveform-data. Output is a JSON file, not a media file.
output_count: 1 format block; emits 1 JSON file
needs_destination: optional (defaults to 24-hour temp storage — warn the user). The portal table lists destination as required; MCP still omits it when the user gave no bucket — never fabricate key/secret.
based_on: content/tutorials/transcoding/waveform.md
---

# Recipe — Waveform Data Generation

A single `waveform` format block analyzes the audio track of your source and emits a JSON file in the **waveform-data v2** format (BBC audiowaveform / peaks.js / waveform-data compatible). The JSON contains per-segment min/max peak values — ready to feed directly into a player waveform renderer.

**Encoder version 2 only.**

## Inputs

- `source` — public URL of a video or audio file.
- `destination` — optional. If omitted, the JSON lands in 24-hour temp storage (disclose that). See `qencode://docs/storage`. Never invent `key`/`secret`.

## Basic waveform (8-bit resolution)

```json
{
  "query": {
    "encoder_version": 2,
    "source": "https://example.com/podcast.mp4",
    "format": [
      {
        "output": "waveform"
      }
    ]
  }
}
```

Omitting `waveform_bits` defaults to `8`. Omit `destination` unless the user supplied a real bucket/URL.

## High-resolution waveform (16-bit)

```json
{
  "query": {
    "encoder_version": 2,
    "source": "https://example.com/podcast.mp4",
    "format": [
      {
        "output": "waveform",
        "waveform_bits": 16
      }
    ]
  }
}
```

Use `waveform_bits: 16` when you need finer peak precision (e.g. audio editors). For typical player UI waveforms, `8` is sufficient and produces a smaller file.

## Parameters

| Parameter | Type | Required | Description |
|---|---|---|---|
| `output` | string | Required | Must be `"waveform"`. |
| `waveform_bits` | integer | Optional | Peak resolution: `8` or `16`. Defaults to `8`. |
| `destination` | object/array | Optional | Storage for the JSON. Omit for 24-hour temp storage (disclose). |

## Output JSON structure

The completed job delivers a single JSON file in waveform-data v2 format:

```json
{
  "version": 2,
  "channels": 1,
  "sample_rate": 44100,
  "samples_per_pixel": 256,
  "bits": 8,
  "length": 36295,
  "data": [-1, 2, -3, 4, "..."]
}
```

| Field | Description |
|---|---|
| `version` | Format version (always `2`). |
| `channels` | Always `1` — audio is downmixed to mono. |
| `sample_rate` | PCM sample rate in Hz. |
| `samples_per_pixel` | Number of audio samples represented by one (min, max) pair. |
| `bits` | Value resolution: `8` or `16`. Matches the `waveform_bits` param. |
| `length` | Number of (min, max) pairs in `data`. |
| `data` | Flat array of (min, max) pairs. Length is always `length * 2`. |

Value ranges in `data`:
- `bits: 8` → **-128** to **127**
- `bits: 16` → **-32768** to **32767**

## Reading the result

Watch the job with `list_jobs`. The JSON URL is in the status payload (`texts[]` / similar). Read it with `fetch_job_result`. For an `s3://` URL, call `get_download_url` first.

## Other storage backends

This connector writes outputs only to Qencode Media Storage (or 24-hour temp storage). AWS, R2, B2, Azure, FTP/SFTP and presigned destinations are rejected — see **`qencode://docs/storage`**.

## Schema pointers

- `start_encode2.query.format[].output` — `"waveform"`
- `start_encode2.query.format[].waveform_bits` — `8` or `16` (default `8`)
- `start_encode2.query.format[].destination` — optional; omit for temp storage
- `start_encode2.query.encoder_version` — must be `2`

See also: `qencode://docs/best-practices` and `qencode://docs/storage`.

## Gotchas

- `encoder_version: 2` is **required** — waveform output is not available on encoder version 1.
- Audio is always downmixed to **mono** (`channels: 1`); multi-channel source content is mixed down before analysis.
- The `data` array length is always `length * 2` (alternating min/max pairs, not separate arrays).
- Disclose 24-hour temp storage when `destination` is omitted.
