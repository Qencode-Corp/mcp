# Qencode Transcoding API — Gotchas

Things that aren't obvious from a quick read of the schema. Consult this list before submitting jobs or interpreting failures.

## 1. The `query` field is double-wrapped

The `query` form field on `POST /v1/start_encode2` expects JSON shaped like `{"query": {...transcoding params...}}`, NOT the inner transcoding params alone.

**Wrong** — returns error 19, "query field is required":
```
query={"source": "...", "format": [...]}
```

**Right:**
```
query={"query": {"source": "...", "format": [...]}}
```

The schema field's `data_type` is `"json"`, which suggests the inner object is enough. It isn't. The cURL example in the public docs shows the wrapping clearly.

## 2. `status_url` points at a master endpoint

`/v1/start_encode2` returns a `status_url` that targets a specific master host (e.g. `https://prod-nyc3-1-api-do.qencode.com/v1/status`). The docs note: "always get job status using the endpoint specified as last value returned in `status_url`."

In practice the public `https://api.qencode.com/v1/status` endpoint also works for basic polling, but for production code you should follow `status_url` — the master is authoritative and avoids a routing hop.

## 3. Submission can drop the connection mid-request

The Qencode edge occasionally drops `/v1/start_encode2` connections without sending a response (`httpx.RemoteProtocolError: Server disconnected without sending a response` / curl `HTTP/2 GOAWAY`). This is transient — a single retry succeeds in nearly all cases. Don't retry indefinitely; one retry is enough.

## 4. Tokens have lifecycles

- `token` (from `/v1/access_token`) — a session token tied to your `api_key`. Reuse it across many `create_task` calls; don't call `/v1/access_token` per job.
- `task_token` (from `/v1/create_task`) — single-use. Every `start_encode2` needs a fresh `task_token`.
- `expire` field on the access token is a UTC datetime string; refresh before it expires.

## 5. Source URI shapes

`query.source` accepts:
- HTTPS URL: `https://example.com/video.mp4`
- Media Storage object: `cdn_url` (public) or `destination_url` (private) from `list_objects`
- Presigned GET URL the user generated for their own bucket (https, signature in the query string)
- **Not** a URL with credentials in it (`s3://KEY:SECRET@bucket/…`, `https://user:pass@…`): this connector rejects it and the agent must not ask the user for keys
- TUS upload reference: `tus:<file_uuid>` after a direct upload via `/v1/upload_file`
- Stitch list: use the top-level `stitch` array instead of `source` to concatenate multiple inputs. Each `stitch[].url` follows the same Media Storage copy rule as `source` (`cdn_url` public / `destination_url` private).

## 6. Output storage — see `qencode://docs/storage`

Everything about `destination` (Media Storage-only policy, omitted-destination behavior, fan-out, cache headers) is in `qencode://docs/storage`. The most-common pitfalls to remember:

- Omitting `destination` puts outputs in **24-hour temp storage** — files vanish.
- This connector accepts only Qencode Media Storage destinations, without `key` / `secret`. AWS, R2, B2, Azure, FTP/SFTP and presigned PUT URLs are rejected before submit; do not ask the user for storage credentials.
- Don't send `permissions` or `storage_class` — Qencode S3 rejects them.
- **`destination.url` must NOT end with a trailing `/`** — see §6a below.
- **Qencode Media Storage:** copy `{destination_prefix}/{new key}` — see §6b.
  `s3://<bucket>/…` is not that. Do not reuse a listed object's `destination_url` as dest.

## 6a. `destination.url` must not end with a trailing slash

The API rejects any `destination.url` that ends in `/`, **at submit time**, for every output type — including folder outputs like `advanced_hls`, `advanced_dash`, `thumbnails`, `speech_to_text`. The job fails synchronously; this MCP surfaces it as the opaque **`Qencode error 19: Unknown error`** (code 19 is not in the published error table), while the portal shows the real message *"Field destination URL: must not end with a slash '/'"*.

**Wrong** (returns error 19 at submit):
```json
"destination": { "url": "s3://us-west.s3.qencode.com/yourbucket/hls/" }
```

**Right** (folder prefix, no trailing slash — the encoder appends filenames under it):
```json
"destination": { "url": "s3://us-west.s3.qencode.com/yourbucket/hls" }
```

This is easy to hit on HLS/DASH because a folder prefix *feels* like it should end in `/`. It must not. If you are composing from an older recipe snippet that shows a trailing slash, strip it.

## 6b. Media Storage destination comes from list tools, not a recipe host

Two composition mistakes look like a missing bucket. Neither is.

**Short form `s3://<bucket>/<key>`** — the API treats this as generic S3 and rejects it at submit (`'key'` / `'secret'` key is required; this MCP surfaces that as a tool `error` instead of opaque error 19). It is **not** a Qencode Media Storage URL, even when `<bucket>` is a name from `list_buckets`.

**Assembling the regional host** — `s3://us-west.s3.qencode.com/my-eu-bucket/out.mp4` when the bucket is `eu-central`, or using prod `s3.qencode.com` on QA (`s3-qa`). Submit succeeds, encode reaches 100%, save fails with `No such bucket`. Copy `{destination_prefix}/{new filename or folder}` from `list_buckets` / `create_bucket`. Do not copy a listed object's `destination_url` as dest (that is the existing file, often the source). Do not copy `us-west` from a recipe and do not copy the region from a CDN URL.

**File vs folder.** Dest is always a **new** path under `destination_prefix`. HLS/DASH, `speech_to_text`, `video_intelligence`, and `thumbnails` write a **folder** of files: `{destination_prefix}/hls` (no trailing slash). `destination_url` on a listed object is that object's read address (`source` / stitch / subs), not a dest.

This MCP refuses those dest/source mistakes **before** the encoder runs (successful tool result with `error`, not `isError`): unknown bucket, URL that does not start with the listed `destination_prefix` (wrong region or `s3` vs `s3-qa`), file dest whose exact key already exists, or a private `s3://` fetch URL whose object is missing. Folder dests are not occupancy-checked — S3 has no directories.

**Other URLs the encoder fetches** (`stitch[].url`, `format[].distorted`, `subtitles.sources[].source`, `logo.source`, `media_prompt`) follow the same public/`cdn_url` vs private/`destination_url` rule as `source`. Video Intelligence is https-only: private Media Storage cannot be the `source` (see §13).

This MCP rejects the short form at `transcode_video` / `start_encode2_raw`. It cannot rewrite a wrong host — you must copy the prefix the portal returned. See `qencode://docs/storage`.

## 7. `encoder_version: 2` is the right default

`query.encoder_version` accepts `1` or `2`. **Always set `2`** unless the user explicitly needs a V1-only feature (currently VMAF). Stitch jobs use v2. V1 has caused audio-out-of-sync output in production and lacks per-title encoding, AV1, and advanced HLS/DASH packaging. See `qencode://docs/best-practices` §1.

`transcode_video` sets `encoder_version` automatically when omitted. `start_encode2_raw` does not — the agent must add it.

## 8. V2-only outputs fail cryptically without `encoder_version: 2`

Several newer outputs (`smart_thumbnail`, `ai_detection`, `video_intelligence`, `m4a`, …) require **encoder v2**. If `encoder_version` is omitted on a `start_encode2_raw` job, the worker often dies during encoding with:

```
Bad output format 'smart_thumbnail'
```

The format name is valid — the v1 encoder simply doesn't implement it. Use `transcode_video` (auto-injects v2) or set `"encoder_version": 2` explicitly in `start_encode2_raw`.

## 9. Don't poll `/v1/status` from the agent

The `/v1/status` endpoint is rate-limited per project. After you submit a job,
call `list_jobs` in the same reply — the jobs card refreshes itself about every
5s while any row is still in flight. Do **not** hand-roll a repeated
`get_job_status` loop: that snapshot has no stop condition. Use `get_job_status`
/ `get_job_status_detailed` only for a single on-demand snapshot. If a listed
job is already Done: `open_player` for playable video, `fetch_job_result` for
json/txt (give the user the URL and the extracted content). If you hit
`/v1/status` yourself (direct API), keep a comfortable interval (≥5s).

## 10. Callbacks fire on each subtask only if you ask

`callback_url` alone fires once when the whole job finishes. To get per-format-output callbacks (useful for ABR ladders where individual renditions complete at different times), set `use_subtask_callback: 1`.

## 11. In-flight `/v1/status` may return `null` output arrays

While a job is queued or processing, `images`, `videos`, `audios`, `texts`, and `warnings` often arrive as JSON `null` instead of `[]`. The MCP server normalises those to empty arrays before returning status to clients — slow outputs like `smart_thumbnail` can take tens of seconds, so mid-poll snapshots with `null` arrays are normal upstream.

## 12. VMAF needs two URLs — `source` and `distorted`

VMAF compares a **reference** video against a **distorted** (encoded/degraded) version. Both are required:

- `query.source` — the original / reference clip
- `format[].distorted` — the encoded version to score (separate URL, not a second `source`)

For Media Storage objects, copy `cdn_url` (public) or `destination_url` (private) for **both** — same rule as any other input URL. Do not assemble the host.

Omitting `distorted` fails with `Field distorted must be not empty`. VMAF also requires `encoder_version: 1` (`transcode_video` picks v1 automatically when any output is `vmaf`). See `qencode://recipe/vmaf_quality`.

## 13. Video Intelligence uses `mode`, not `features`

The analysis type is `format[].mode`, one of: `description`, `categorization`, `moderation`, `search`, `custom`. There is no `features` array — agents often invent `features: ["description"]`, which the API rejects.

Requires `encoder_version: 2`. `source` must be `https://` (not `s3://` or `tus:`). A public Media Storage object is its `cdn_url`. A private object has no HTTPS CDN URL — Video Intelligence cannot read it; tell the user, do not substitute `destination_url` or a presigned GET. `media_prompt` (search-by-image) is the same https-only rule.

**Duration limits (enforced by API — check before submit):**

| Mode | Minimum | Maximum |
|------|---------|---------|
| `description`, `categorization`, `moderation`, `custom` | **4 seconds** | 1 hour |
| `search` | **4 seconds** | 4 hours |

Clips below the minimum fail with the generic `Unable to process video file` — not a clear “too short” message. `sample-5s.mp4` (~5.8 s) now clears the 4 s floor for `description`. Sources longer than **1 hour** must be trimmed or split before non-search modes. Run a `metadata` job or ask the user for duration; refuse/warn instead of submitting. See `qencode://recipe/video_intelligence`.

## 14. AI Upscaling is `format[].ai_upscale`, not `query.upscale`

Legacy `query.upscale: 1` only allows **plain** resize above the source dimensions. **AI Upscaling** is a different feature:

- Set `ai_upscale: 1` (and optional `ai_upscale_mode`) on the **format** object
- Requires `encoder_version: 2`
- Only `mp4`, `advanced_hls`, `advanced_dash`
- Must set `width` and/or `height` (do not rely on `resolution` alone)
- Mode limits: `standard` / `premium` → longest side ≤ 16384; `max` → total pixels ≤ 14,745,600

See `qencode://recipe/ai_upscaling`.

## 15. Analysis / transcript results live in a FILE — read it with `fetch_job_result`

Several outputs put the real answer in a **file**, not in the `/v1/status`
payload: `video_intelligence` (`description.json` / `categorization.json` /
`moderation.json` / `custom.json` / `search.json`), `ai_detection`
(`ai_detection.json`), `vmaf` (scores `.json`), `metadata` (ffprobe `.json`),
and `speech_to_text` (`transcript.txt`, `timestamps.json`, `subtitles.srt`,
`subtitles.vtt`, plus `-<lang>` translations).

**`texts[].meta` is not the answer.** Fields like `meta.categories`,
`meta.description`, `meta.result`, `meta.verdict` often come back **`null`
even on a fully successful job**. Status keeps only a light summary for
cheap polling; the structured deliverable is written to the result file.
Never report "empty"/"null" from `meta` alone.

**Canonical file URL:**
```
file_url = texts[i].url.rstrip("/") + "/" + texts[i].storage.names.<type>
```
Examples: `…/categorization.json`, `…/ai_detection.json`, `…/transcript.txt`,
`…/timestamps.json`, `…/subtitles.srt`, `…/subtitles.vtt`. Some single-file
outputs (`metadata`, `ai_detection`, `vmaf`) may already expose a full `.json`
URL in `texts[]` / `videos[]` — use that as-is.

**Read that file with the `fetch_job_result` tool, not a generic web fetch.**
The file lands in Qencode storage whose bare bucket domain answers `robots.txt`
with a `403` and sits behind Cloudflare bot management, so some clients' built-in
fetchers fail with a silent "failed to fetch" on a URL that opens fine in a
browser. `fetch_job_result` fetches it **server-side** (past those barriers) and
returns the parsed `result_json` plus raw `result_content`. Give the user
BOTH the file URL and a summary of that content. It accepts only
`https://` text/JSON URLs — for an `s3://` result URL (a bucket destination),
call `get_download_url(bucket, key)` first and pass the resulting https URL. For
binary media (mp4/jpg/…) don't use this tool — hand the URL to the user or use
`get_download_url`.

## 16. VR Mode (`vr_mode`) ≠ 360 metadata injection

Two different “VR / 360” features — pick by intent:

| Intent | Parameter | Recipe |
|--------|-----------|--------|
| Flatten VR180/360 stereoscopic → **flat 2D** | `vr_mode: 1` on format (or on each `stream[]` for HLS/DASH) | `qencode://recipe/vr_mode` |
| Keep immersive + embed spatial tags for VR players | `inject_360_metadata` | `qencode://recipe/vr_360` |

- Requires `encoder_version: 2`
- Do not combine both on the same output
- Source for flatten: SBS or top-bottom stereo, aspect ~1.8–2.2, equirectangular or fisheye

## 17. HLS / DASH without `stream[]` is rejected at submit

`advanced_hls`, `advanced_dash`, `webm_dash`, and `hls_audio` are **not** a drop-in `output` swap on the MP4 shape. They require a non-empty `stream[]` array; encode params (`video_codec`, `resolution`, `audio_codec`, …) go on each stream object, not on the format object.

**Wrong** — rejected at submit as opaque `Qencode error 19: Unknown error` (portal: *"Stream object should be specified for HLS or DASH output."*):
```json
{"query": {"source": "...", "encoder_version": 2, "format": [{"output": "advanced_hls"}]}}
```

**Right** — at least one stream object (full ladder in `qencode://recipe/hls_abr`):
```json
{
  "output": "advanced_hls",
  "segment_duration": 6,
  "stream": [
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
```

This MCP rejects the bare form at the `transcode_video` / `start_encode2_raw` boundary (before `/v1/start_encode2`) and points at the recipe. If you still see error 19 on an HLS/DASH job, compare the payload to `qencode://recipe/hls_abr` rather than assuming a backend outage.

## 18. HTML overlay uses `logo.source`, not a separate output

Animated HTML/CSS overlays are **not** a new `output` type. Point `format[].logo.source` at a public HTML URL (same `logo` object as a PNG watermark). Set `width` / `height` for the render viewport. See `qencode://recipe/watermark_logo`.

Do **not** tell the user Qencode cannot burn HTML — that was true of the old image-only recipe, not the API.

## 19. Smart crop ≠ `resize_mode: "crop"`

`smart_crop: 1` is subject-aware reframing (needs `aspect_ratio` like `"9:16"`, encoder v2, `mp4` / `advanced_hls` / `advanced_dash` only). `resize_mode: "crop"` is a static letterbox/crop. Do not substitute one for the other. See `qencode://recipe/smart_crop`.

## 20. Forensic watermark ≠ image / HTML `logo`

`forensic_watermark` (DoveRunner, `advanced_hls` only) embeds an invisible A/B session ID for leak tracing. It is not a visible logo. Visible branding stays on `logo` (`qencode://recipe/watermark_logo`). See `qencode://recipe/drm_forensic_watermark`.

## 21. Thumbnail grab is `time` or `frame_number`, not `start_time`

`output: "thumbnail"` needs one of:

- `time` — fraction of duration in **0.0–1.0** (`0` first frame, `0.5` midpoint, `1` last). Official docs: *Moment in video (% from video duration)*.
- `frame_number` — absolute frame index. Wins if both are set.

Official tutorial: [Create thumbnails](https://docs.qencode.com/tutorials/transcoding/thumbnails/).

`start_time` is **clip trim** (with `duration`), the same field used on MP4/STT. It does not pick the poster. `{"output": "thumbnail", "start_time": 51}` fails with *Either 'time' or 'frame_number' field must be specified for output 'thumbnail'*.

To grab second N, convert `time = N / source_duration` (run a `metadata` job if duration is unknown). Do not put seconds in `time` either — values outside 0–1 fail with opaque error 19. This MCP rejects a thumbnail that has neither `time` nor `frame_number` (including `start_time`-only) at `transcode_video` / `start_encode2_raw`. See `qencode://recipe/thumbnails`.

