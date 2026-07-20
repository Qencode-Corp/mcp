# Qencode Transcoding API — Composition Best Practices

Authoritative defaults for building a `query` JSON. These override the schema's apparent defaults — the schema documents what's *allowed*, this document captures what's *operationally correct*.

When composing a query (manually or from any recipe), apply these unless the user explicitly opts out.

## 1. `encoder_version: 2` at the top of `query`

Always set `"encoder_version": 2`. V1 covers only a small legacy subset of features (notably VMAF and stitching) and has caused audio-out-of-sync output in production. Don't pin V1 unless the user explicitly needs a V1-only feature.

**MCP tools:** `transcode_video` injects `encoder_version` when you omit it — `2` by default, `1` when any requested output is `vmaf`. `start_encode2_raw` does **not** auto-inject; you must include `encoder_version` in the query yourself.

## 2. Sizing — prefer `resolution` over `height`

To preserve source aspect ratio, use `resolution` (smaller side of the frame). It works for both landscape and portrait sources:

- `resolution: 1080` → 1920×1080 landscape, 1080×1920 portrait
- `resolution: 360` → 640×360 landscape, 360×640 portrait

Use `width`, `height`, or `size` only when the user explicitly wants an exact dimension or to force a particular aspect ratio (with `resize_mode: "crop"`).

## 3. Audio codec — `libfdk_aac`, not `aac`

Use `"audio_codec": "libfdk_aac"` by default. Only fall back to `"aac"` if the user explicitly forbids libfdk_aac (e.g. licensing constraints).

## 4. Quality vs bitrate — but per-title supersedes both

When per-title is OFF, default to CRF: `"quality": 22` per format/stream. CRF produces better quality per byte than constant-bitrate. Use `"bitrate"` only when the user has a specific target bitrate (CDN contract, broadcast spec, fixed bandwidth budget).

**When `optimize_bitrate: 1` is enabled (next rule), `quality` and `bitrate` are both ignored** — per-title picks the CRF itself. Don't include either alongside `optimize_bitrate: 1`.

## 5. Per-title encoding instead of two-pass

**Never** use `"two_pass": 1`. Use Per-Title Encoding:

```json
"optimize_bitrate": 1
```

That's the whole thing — **don't pair with `quality` or `bitrate`** (per-title overrides them). Better quality than two-pass with one-pass wall-clock time. Per-title picks the optimal CRF per scene/source automatically.

`min_crf` / `max_crf` / `adjust_crf` are optional bounds on the auto-picked CRF — leave them off by default and let per-title pick the full range. Add them only when you need a hard quality floor or ceiling for a specific deliverable (see `qencode://recipe/per_title_encoding` for tuning details).

## 6. Storage — see `qencode://docs/storage`

Output destinations have their own canonical reference: `qencode://docs/storage`. Read it whenever the user mentions where outputs should land, a specific cloud provider, public/private access, ACLs, cache headers, or copying to multiple buckets.

Headline rules to remember at composition time:

- **Never fabricate a `destination`.** If the user hasn't given you a real bucket/URL, do **not** invent one (e.g. `s3://qencode-test-results/…`). A made-up bucket is rejected — and a made-up bucket *with* made-up `key`/`secret` still fails on upload.
- **Bucket creation is intent-gated.** Create or select a Media Storage bucket (`create_bucket` / `list_buckets`) only when the user **explicitly** asks to create/keep the output in a bucket, **or** prior context clearly shows they want to keep the result long-term / not have it expire ("archive this", "keep it", "I'll need it later", "create a bucket for it"). In that case use an existing or new bucket and set its `s3://…` URL as the `destination`.
- **"I have no bucket" is NOT a request to make one.** A user who merely says they lack somewhere to save it — "I don't have a bucket", "nowhere to save it", "no storage" — is the default temp-storage case: omit `destination` and disclose it. Do **not** call `create_bucket`, `list_buckets`, `get_download_url`, or `download_url_to_bucket` to manufacture a destination.
- **No long-term intent → temporary storage, and disclose it.** A request that merely lacks a destination — or a vague "save it" / "I don't have a bucket" — is **not** long-term intent. Omit `destination` (24-hour temp storage). The disclosure is **mandatory and non-negotiable**, for **any** output type (including `video_intelligence` and the other analysis outputs): the same user-facing message that submits or reports the job must state, in plain words, that the result went to **temporary** storage and is **deleted ~24h** after the job completes (not for production). Use explicit wording — "temporary", "24-hour", "expires", "deleted" — not a vague hint, and include it even if the result comes back empty or errors. Do **not** `create_bucket` / scan `list_buckets` to fill a missing destination — provisioning account-level resources unasked is worse than a temp-storage disclosure. When unsure, default to temp storage and offer to store it durably.
- **Qencode S3 (`*.s3.qencode.com`):** omit `key`, `secret`, `permissions`, and `storage_class`.
- **Cloudflare R2:** include `key`+`secret`; omit `permissions` and `storage_class`.
- **AWS S3:** include `key`+`secret`; `permissions` and `storage_class` are supported.
- **Other backends** (B2 native, Azure Blob, FTP/SFTP, generic S3-compatible): see the per-provider examples and compatibility matrix in `qencode://docs/storage`.

`destination` also accepts an array for fan-out to multiple destinations — see `qencode://docs/storage` for the syntax.

## 7. HLS / DASH — per-rendition params go on `stream[]`

For `output: "advanced_hls"` or `"advanced_dash"`, the entire per-rendition encoding spec lives on each `stream[]` entry. The format level only carries packaging settings, the destination, and per-title bounds. The schema's per-attribute descriptions are explicit — most format-level params end with "For HLS or DASH output specify this parameter on stream object level."

**On each `stream[]` entry:**
- `video_codec`, `audio_codec`
- `framerate`, `keyframe`
- `optimize_bitrate` for per-title encoding (and `min_crf` / `max_crf` / `adjust_crf` if you bound it) — **OR** `quality` (CRF) **OR** `bitrate` (CBR); these three are mutually exclusive — pick one quality control per stream
- `audio_bitrate`
- `resolution` (or `size` / `width` / `height`)
- `rotate`, `aspect_ratio`, `two_pass` (rare)

**Stays at the format level:**
- `output`, `destination`
- `segment_duration`, `fmp4`, `separate_audio`, `playlist_name` (packaging)

```json
"output": "advanced_hls",
"segment_duration": 6,
"destination": { /* ... */ },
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
```

Without explicit `framerate` and `keyframe` per stream, segments may not be cut on keyframe boundaries — players will fail to switch ABR ladders cleanly or will stutter.

> **Schema digest note:** the `stream` object's `attributes` array in `transcoding.json` only enumerates `chunklist_name`. The authoritative source for what goes on the stream object is the format-level attribute *descriptions* — most end with "For HLS or DASH output specify this parameter on stream object level."

The keyframe interval should divide `segment_duration × framerate` cleanly:

| framerate | segment_duration | keyframe | GOPs per segment |
|---|---|---|---|
| 30 | 6 | 60 | 3 |
| 30 | 4 | 60 | 2 |
| 24 | 6 | 48 | 3 |
| 25 | 6 | 50 | 3 |
| 60 | 6 | 60 | 6 |

For source content with non-standard frame rates (film at 24, PAL at 25), match the source rather than forcing 30.

## 8. Awaiting jobs — use `wait_for_job`, report facts, don't guess

- **Await with `wait_for_job` (once).** It is bounded by `timeout_seconds`
  (default 600s) and a hard `MAX_POLLS` ceiling, so it always returns. **Do NOT
  hand-roll a repeated `get_job_status` loop** ("check again … check again") —
  `get_job_status` is a one-shot snapshot with no stop condition, so an
  agent-driven loop effectively polls forever. Reserve `get_job_status` /
  `get_job_status_detailed` for a single snapshot the user explicitly asks for.
  For slow jobs (Video Intelligence, per-title, long ABR) pass a larger
  `timeout_seconds` rather than looping snapshots.
- **Non-terminal return = say so, don't resubmit.** If `wait_for_job` returns
  with `status` not `completed` / `error` (it hit the deadline or `MAX_POLLS`),
  report the last observed `status` + `percent` verbatim, hand the user the
  `task_token` + `status_url` to check later, and do **not** silently start a
  new job.
- **Never invent a root cause.** State a failure reason ONLY from the returned
  `error` / `error_description` (or the parsed result file). Do not infer a
  cause the API did not report — e.g. don't blame a duration/resolution minimum
  you already verified is satisfied. Check such limits *before* submit; at
  read-time, quote what the API actually returned.

## Quick recap (the skeleton every recipe starts from)

```json
{
  "query": {
    "source": "<URL>",
    "encoder_version": 2,
    "format": [
      {
        "output": "...",
        "video_codec": "libx264",
        "audio_codec": "libfdk_aac",
        "resolution": 720,
        "optimize_bitrate": 1,
        "audio_bitrate": 128,
        "destination": { /* see §6/§7 */ }
      }
    ]
  }
}
```

For HLS/DASH, the format block omits all per-rendition params and instead carries a `stream[]` array; each entry holds `video_codec`, `audio_codec`, `resolution`, `framerate`, `keyframe`, `optimize_bitrate`, `audio_bitrate` per rung. See §7.
