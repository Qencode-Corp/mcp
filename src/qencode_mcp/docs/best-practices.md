# Qencode Transcoding API — Composition Best Practices

Authoritative defaults for building a `query` JSON. These override the schema's apparent defaults — the schema documents what's *allowed*, this document captures what's *operationally correct*.

When composing a query (manually or from any recipe), apply these unless the user explicitly opts out.

## 1. `encoder_version: 2` at the top of `query`

Always set `"encoder_version": 2`. V1 covers only a small legacy subset of features (notably VMAF) and has caused audio-out-of-sync output in production. Don't pin V1 unless the user explicitly needs a V1-only feature (currently VMAF). Stitch jobs use v2 like everything else.

**MCP tools:** `transcode_video` injects `encoder_version` when you omit it — `2` by default, `1` when any requested output is `vmaf`. `start_encode2_raw` does **not** auto-inject; you must include `encoder_version` in the query yourself.

## 2. Sizing — prefer `resolution` over `height`

To preserve source aspect ratio, use `resolution` (smaller side of the frame). It works for both landscape and portrait sources:

- `resolution: 1080` → 1920×1080 landscape, 1080×1920 portrait
- `resolution: 360` → 640×360 landscape, 360×640 portrait

Use `width`, `height`, or `size` only when the user explicitly wants an exact dimension or to force a particular aspect ratio (with `resize_mode: "crop"`).

**Exception — AI Upscaling:** when `ai_upscale: 1`, you **must** set `width` and/or `height` on the format object (validation requires them). Do not use `resolution` alone for AI Upscaling. See `qencode://recipe/ai_upscaling`.

## 3. Audio codec — `libfdk_aac`, not `aac`

Use `"audio_codec": "libfdk_aac"` by default. Only fall back to `"aac"` if the user explicitly forbids libfdk_aac (e.g. licensing constraints).

**Exception — WebM outputs (`webm_dash`):** WebM containers only support Vorbis and Opus audio. Use `"libvorbis"` (default for compatibility) or `"libopus"` (preferred for quality/efficiency). Never set `libfdk_aac` or `aac` on a WebM format — it will error.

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

Output destinations have their own canonical reference: `qencode://docs/storage`. Read it whenever the user mentions where outputs should land, a specific cloud provider, public/private access, cache headers, or copying to multiple buckets.

Headline rules to remember at composition time:

- **Only Qencode Media Storage destinations.** This connector rejects any `destination` that is not a Media Storage URL or that carries `key` / `secret` (AWS, R2, B2, Azure, FTP/SFTP, presigned PUT). If the user wants files in their own storage, encode to Media Storage or temp storage and tell them to copy the files themselves or use the Qencode portal/API. Never ask for storage credentials. Input URLs (`source`, `stitch[]`, `distorted`, `logo.source`, subtitles, `media_prompt`) must not embed credentials (`s3://KEY:SECRET@…`), and `callback_url` must be a public `https://` webhook the user gave you. All of these come back as a normal `{"error": ...}` result, not a failed call.
- **Never fabricate a `destination`.** If the user hasn't named a bucket, do **not** invent one (e.g. `s3://qencode-test-results/…`) — a made-up bucket is rejected.
- **Bucket creation is intent-gated.** Create or select a Media Storage bucket (`create_bucket` / `list_buckets`) only when the user **explicitly** asks to create/keep the output in a bucket, **or** prior context clearly shows they want to keep the result long-term / not have it expire ("archive this", "keep it", "I'll need it later", "create a bucket for it"). In that case use an existing or new bucket and set `destination.url` to `{destination_prefix}/{new filename or folder}` from that bucket.
- **"I have no bucket" is NOT a request to make one.** A user who merely says they lack somewhere to save it — "I don't have a bucket", "nowhere to save it", "no storage" — is the default temp-storage case: omit `destination` and disclose it. Do **not** call `create_bucket`, `list_buckets`, `get_download_url`, or `download_url_to_bucket` to manufacture a destination.
- **No long-term intent → temporary storage, and disclose it.** A request that merely lacks a destination — or a vague "save it" / "I don't have a bucket" — is **not** long-term intent. Omit `destination` (24-hour temp storage). The disclosure is **mandatory and non-negotiable**, for **any** output type (including `video_intelligence` and the other analysis outputs): the same user-facing message that submits or reports the job must state, in plain words, that the result went to **temporary** storage and is **deleted ~24h** after the job completes (not for production). Use explicit wording — "temporary", "24-hour", "expires", "deleted" — not a vague hint, and include it even if the result comes back empty or errors. Do **not** `create_bucket` / scan `list_buckets` to fill a missing destination — provisioning account-level resources unasked is worse than a temp-storage disclosure. When unsure, default to temp storage and offer to store it durably.
- **Qencode Media Storage URL:** copy from the list tools; do **not** assemble
  the host (QA/stage/prod differ; a wrong region encodes then fails at save
  with a misleading "No such bucket"). `s3://<bucket>/…` is **not** a Qencode
  destination and is rejected at submit. Never send `key`, `secret`,
  `permissions`, or `storage_class`.
  **Destination** (public and private — same `s3://` shape): always a **new**
  path `{destination_prefix}/{filename}` or `{destination_prefix}/folder`
  (`advanced_hls` / `advanced_dash` / `speech_to_text` / `video_intelligence` /
  `thumbnails` — no trailing slash). Do **not** copy a listed object's
  `destination_url` as dest — that is the existing file (often the source).
  Docs and the portal ask for a distinct output name. `destination_url` is
  for reading the object, not for saving. This MCP refuses (tool `error`, not
  `isError`) an unknown Media Storage bucket, a dest URL that does not start
  with the listed `destination_prefix`, a file dest whose exact key already
  exists, and a private `s3://` source/stitch/logo/subs object that is missing.
  Folder dests are prefix-only — S3 has no directories.
  **Inputs the encoder fetches** (`query.source`, `stitch[].url`,
  `format[].distorted`, `subtitles.sources[].source`, `logo.source`,
  `media_prompt`): public → `cdn_url`; private → `destination_url`, not a
  presigned GET. **Video Intelligence** `source` / `media_prompt` must be
  `https://`: public Media Storage → `cdn_url`; a private object cannot be a
  VI source (no HTTPS CDN URL — tell the user, do not presign).

`destination` also accepts an array for fan-out to several Media Storage locations — see `qencode://docs/storage` for the syntax.

## 7. HLS / DASH — `stream[]` is required

A format entry that is only `{"output": "advanced_hls"}` (or `advanced_dash` / `webm_dash` / `hls_audio`) is **invalid**. These outputs require a non-empty `stream[]` array. The API rejects the bare form at submit as opaque error 19; the portal message is *"Stream object should be specified for HLS or DASH output."* Do not copy the MP4 shape and swap the `output` string.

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

### WebM DASH (`webm_dash`) — codec constraints

`webm_dash` follows the same per-rendition-on-`stream[]` rule as `advanced_dash`, but the WebM container imposes hard codec constraints:

- **Video:** `libsvtav1` (AV1). `libvpx-vp9` is no longer supported for new jobs — do not use it.
- **Audio:** `libopus` (preferred) or `libvorbis`. No AAC variants are valid inside WebM.

```json
"output": "webm_dash",
"segment_duration": 6,
"destination": { /* ... */ },
"stream": [
  {
    "video_codec": "libsvtav1",
    "audio_codec": "libopus",
    "resolution": 1080,
    "framerate": "30",
    "keyframe": "60",
    "optimize_bitrate": 1,
    "audio_bitrate": 128
  }
]
```

## 8. Watching jobs — `list_jobs`, then deliver the result

- **Always `list_jobs` after submit.** In the same reply as the submit, call
  `list_jobs` with the new `task_token`(s). The jobs card is how the user
  watches progress. While any listed job is still in flight the card
  refreshes itself — you do **not** wait inside a tool call. **Do NOT
  hand-roll a repeated `get_job_status` loop** ("check again … check again")
  — `get_job_status` is a one-shot snapshot with no stop condition, so an
  agent-driven loop effectively polls forever. Reserve `get_job_status` /
  `get_job_status_detailed` for a single snapshot the user explicitly asks for.
- **If the job is already Done, deliver in that same reply.**
  - Playable video (`.mp4` / `.webm` / HLS / DASH): call `open_player` on the
    output URL — do not only paste the link.
  - Analysis / transcript FILE (`.json` / `.txt` / `.srt` / `.vtt` —
    `video_intelligence`, `ai_detection`, `vmaf`, `metadata`,
    `speech_to_text`): call `fetch_job_result` immediately and give the user
    BOTH the file URL and a summary of `result_json` / `result_content`.
    `texts[].meta` (`categories` / `description` / `result` / …) is often
    `null` even on success — by design. Build
    `texts[i].url.rstrip("/") + "/" + texts[i].storage.names.<type>` and
    read it with `fetch_job_result`. For an `s3://` result URL, call
    `get_download_url` first. See `qencode://docs/gotchas` §15.
  If the job is still in flight, stop after `list_jobs`; when the user asks
  again or the card shows Done, then open / fetch as above.
- **Never invent a root cause.** State a failure reason ONLY from the returned
  `error` / `error_description` (or the parsed result file). Do not infer a
  cause the API did not report — e.g. don't blame a duration/resolution minimum
  you already verified is satisfied. Check such limits *before* submit; at
  read-time, quote what the API actually returned.

## 9. Playing a video in the chat (`open_player`)

`open_player` renders a progressive file (`.mp4` / `.webm`) or an adaptive
manifest (HLS `.m3u8`, DASH `.mpd`) inline. QuickTime / `.mov` is rejected —
submit `output: "mp4"` and open the `.mp4`. When a job in this conversation is
already Done with a playable URL, call `open_player` in that same reply — do
not only paste the link.

**A manifest must be a PUBLIC URL.** A presigned one is rejected: the signature
covers only the playlist, while its renditions and segments are relative URLs
that would be fetched unsigned and return `403`, leaving the player spinning
forever. Use the job's output URL, or `cdn_url` from `list_objects` for a
Media Storage object. Never pass a `get_download_url` result as a manifest:
that call always presigns. If `cdn_url` is omitted the bucket is private — a
presigned manifest still cannot play; tell the user HLS/DASH playback needs a
public CDN object. A single private progressive file (`.mp4` / `.webm`) is the
other case: call `get_download_url` and pass that URL to `open_player`. Do not
append anything to it. The same URL also downloads a private file and feeds
`fetch_job_result`.

The player currently accepts only a fixed allowlist of Qencode-hosted domains
on every client. An unlisted URL — including an arbitrary public Media Storage
bucket domain — is rejected before a player opens. The same rule applies to an
optional `poster_url`.

**Canonical scenario when a link is NOT playable on the current client — always
follow it, don't improvise:**

- **QuickTime / `.mov`:** do not retry `open_player`. Tell the user in-chat
  playback needs MP4, submit `output: "mp4"` (not `repack` + `container: "mov"`),
  and open the resulting `.mp4`.
- **Unlisted origin:**
  1. **Do nothing automatically.** Do NOT silently repack, transcode, or upload
     the file, and do NOT retry `open_player` with the same external URL.
  2. **Tell the user** the temporary player policy permits only its fixed
     Qencode host list, so the link cannot be played here. Do not create or
     ingest into a Media Storage bucket: its dynamic hostname is also unlisted.

A normal transcode/repack output on one of the listed temporary-output hosts
also plays. Only public / temporary-storage outputs are supported for now;
signed-cookie / DRM playback does not work inside the chat sandbox yet.

## 10. Listing jobs in the chat (`list_jobs`)

`list_jobs` renders an inline jobs card (status badges, filters, output URLs)
for tokens you already have. There is no account-wide job history on the
transcoding API — pass `task_tokens` from this conversation (up to 20 per
call). ALWAYS call this after every submit. Prefer this over dumping raw
`get_job_status` JSON. Clicking a job ID copies the token; a playable URL
goes to `open_player`. A json/txt result file goes to `fetch_job_result`
(give the user the URL and the extracted content). When `list_jobs` returns
a non-null `next`, follow it in the same reply. While any listed job is
still in flight the card re-calls `list_jobs` itself about every 5 seconds.

## 11. Transmuxing — `repack` format

`repack` re-wraps the source into a different container **without re-encoding** (no quality loss, near-instant). Use it when the user wants to change the container format only (e.g. MKV → MP4, MOV → MP4).

**Supported target containers:** `mp4`, `mov`, `mkv`, `ts`.

**Constraints:**
- The source codec must be compatible with the target container. MP4/MOV support H.264, H.265, AAC; MKV supports most codecs; TS supports H.264 + AAC/MP3.
- No transcoding parameters (`video_codec`, `audio_codec`, `quality`, `bitrate`, `resolution`, etc.) — the stream is copied verbatim.
- `encoder_version: 2` is still required at the query level.

```json
{
  "query": {
    "source": "<URL>",
    "encoder_version": 2,
    "format": [
      {
        "output": "repack",
        "container": "mp4",
        "destination": { /* see §6 */ }
      }
    ]
  }
}
```

If the user asks to "convert MKV to MP4" or "remux without re-encoding", reach for `repack` first — it is faster and lossless. Fall back to a full transcode only if the source codec is incompatible with the target container.

## 12. Thumbnail grab — `time` or `frame_number`, not `start_time`

A singular `output: "thumbnail"` needs `time` (0.0–1.0 fraction of duration) or `frame_number`. Official docs treat `time` as percent of duration (`0` / `0.5` / `1`); `frame_number` is the exact frame index and wins if both are set.

`start_time` is clip trim (with `duration`). It does **not** pick the poster frame. `{"output": "thumbnail", "start_time": 51}` fails later with *Either 'time' or 'frame_number' field must be specified*. To grab second N, convert `time = N / source_duration` (run a `metadata` job if duration is unknown). See `qencode://recipe/thumbnails` and `qencode://docs/gotchas` §21.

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

For WebM DASH, use `output: "webm_dash"` with `video_codec: "libsvtav1"` and `audio_codec: "libopus"` on each stream entry. See §7.

For transmuxing (container change only), use `output: "repack"` with `container` set to the target format. See §11.
