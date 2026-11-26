# Qencode Transcoding API — Error Codes

Reference for diagnosing job failures via this MCP connector. Errors come in two flavors — **API-level** (returned synchronously from `POST /v1/...` calls in the response body's `error` field) and **job-level** (returned in the `/v1/status` response's `error_description` field for jobs that failed at runtime). Each is diagnosed differently.

> **MCP users:** you never configure a Qencode API key or call `/v1/access_token` directly. The MCP server derives a short-lived session token from the portal on your behalf. When codes **2–5** appear, the usual fix is to **disconnect and reconnect the MCP client** (re-run OAuth) or pick the correct project at consent time — not to edit environment variables.

## API-level errors

These come back in the response body of `POST /v1/access_token`, `/v1/create_task`, `/v1/start_encode2`, `/v1/status`, and `/v1/upload_file`. The shape is:

```json
{
  "error": <N>,
  "message": "...",                  // sometimes
  "error_description": "..."         // sometimes
}
```

`error: 0` means success — any other value is a failure.

### Code 0 — Success
**Returned by:** all endpoints (the normal case).
**Meaning:** no error; the call succeeded.

### Code 1 — Internal server error
**Returned by:** any endpoint.
**Likely cause:** transient backend issue.
**How to fix:** retry once after a short delay. If it persists, contact support@qencode.com with the request body and the response.

### Code 2 — API key did not pass validation
**Returned by:** `/v1/access_token` (direct API integrations only; MCP derives tokens via the portal).
**Likely cause:** malformed project API key (wrong characters, truncated, padded with whitespace) on the portal side.
**How to fix (MCP):** reconnect the MCP client and re-authorize. If it persists, check the project's API key in the [portal](https://portal.qencode.com/project/my_projects) is valid.
**How to fix (direct API):** confirm the key in the portal and pass it verbatim to `/v1/access_token`.

### Code 3 — API key not found
**Returned by:** `/v1/access_token` (direct API integrations only).
**Likely cause:** key is correctly formatted but doesn't match any project (revoked, deleted project, wrong environment).
**How to fix (MCP):** reconnect and pick the correct project at the OAuth consent screen.
**How to fix (direct API):** verify the key is current in the portal; rotate if needed.

### Code 4 — Token did not pass validation
**Returned by:** any endpoint taking a `token` argument (`/v1/create_task`, `/v1/status`).
**Likely cause:** the session token is malformed (truncated, edited).
**How to fix (MCP):** retry the tool call; the server re-derives session tokens automatically. If it persists, reconnect the MCP client.
**How to fix (direct API):** re-issue a session token via `/v1/access_token`.

### Code 5 — Token not found / expired
**Returned by:** any endpoint taking a `token` argument.
**Likely cause:** the session token aged out (~24h for manually issued tokens) or the project was deleted.
**How to fix (MCP):** retry the tool call; the server re-derives session tokens automatically. If it persists, reconnect the MCP client.
**How to fix (direct API):** re-issue via `/v1/access_token` before the `expire` time.

### Code 6 — Service is suspended
**Returned by:** any endpoint.
**Likely cause:** billing issue on the project (unpaid invoice, hard-credit limit hit).
**How to fix:** resolve at https://portal.qencode.com — billing/usage tabs.

### Code 7 — Internal server error
**Returned by:** any endpoint. Same as code 1; backend distinguishes the two internally.
**Likely cause:** transient backend issue.
**How to fix:** retry once. Persistent failures → contact support@qencode.com.

### Code 8 — System busy
**Returned by:** any endpoint, especially `/v1/start_encode2` during peak load.
**Likely cause:** rate limit or capacity throttle.
**How to fix:** wait the number of seconds returned in the response (look for a `retry_after` field) and retry. Don't retry faster than the suggested delay or you'll deepen the backoff.

### Code 9 — Payload value is too long
**Returned by:** `/v1/start_encode2` when `payload` is set.
**Likely cause:** the `payload` argument (opaque user data passed through to callbacks) exceeds the size limit.
**How to fix:** shrink the payload or store it externally and reference by ID instead.

### Code 10 — Project not found
**Returned by:** any endpoint.
**Likely cause:** unusual — the API key resolved to a project that no longer exists or was migrated.
**How to fix:** contact support@qencode.com with your project ID.

### Code 11 — Profile field value did not pass validation
**Returned by:** `/v1/start_encode2` when using profile references.
**Likely cause:** profile reference is malformed.
**How to fix:** double-check the profile name/UUID in https://portal.qencode.com; case-sensitive.

### Code 12 — Profile not found
**Returned by:** `/v1/start_encode2` when using profile references.
**Likely cause:** the named profile doesn't exist in this project (typo, wrong project, deleted profile).
**How to fix:** list profiles in the portal; use the exact name. Profiles are per-project — a profile in project A is invisible to project B.

### Code 13 — task_tokens field did not pass validation
**Returned by:** `/v1/status`.
**Likely cause:** the `task_tokens` value sent isn't a string or comma-separated list of strings.
**How to fix:** ensure it's `"abc123"` or `"abc123,def456"`, not a JSON array or other shape.

### Code 14 — A required field is missing
**Returned by:** any endpoint.
**Likely cause:** a required parameter wasn't sent.
**How to fix:** check the response — it usually names the missing field. Cross-reference `qencode://schema/digest` for which fields are required per endpoint.

Codes **16, 18, 19, 21, 22** are in the [QA docs](https://docs-qa.qencode.com/api-reference/transcoding/) error table (as of Aug 2026). Production [docs.qencode.com](https://docs.qencode.com/api-reference/transcoding/) still stops at 14. There is no code 15, 17, or 20.

### Code 16 — token already used (`ERROR_TOKEN_ALREADY_USED`)
**Returned by:** `/v1/start_encode2` (and any endpoint taking a single-use `token`).
**Likely cause:** the `task_token` from `/v1/create_task` was already consumed. Task tokens are single-use.
**How to fix (MCP):** retry the tool call; this MCP mints a fresh task token on each `transcode_video` / `start_encode2_raw`. If a session-token reuse error persists, reconnect the MCP client.
**How to fix (direct API):** call `/v1/create_task` again and submit with the new token.

### Code 18 — processing queue is full (`ERROR_QUEUE_IS_FULL`)
**Returned by:** `/v1/start_encode2`, `/v1/create_task`.
**Likely cause:** the project's encode queue has no free slots.
**How to fix:** wait and retry with exponential backoff. Distinct from code 8 (system-wide busy) and code 22 (queued-task cap). If the queue stays full persistently, contact support@qencode.com.

### Code 19 — request parameters failed validation (`ERROR_VALID_PARAMS`)
**Returned by:** `/v1/start_encode2` (and occasionally other endpoints).
QA docs: *"One or more request parameters failed validation."* Production docs still omit this row, so older MCP replies said `Qencode error 19: Unknown error`. Same code, same causes — three are commonly observed in practice:

1. **`destination.url` ends with a trailing `/`** (most common). The backend rejects it — the portal shows the real message *"Field destination URL: must not end with a slash '/'"*. Affects every output type, including folder outputs (`advanced_hls`, `advanced_dash`, `thumbnails`, `speech_to_text`).
   **How to fix:** strip the trailing slash — use `.../hls`, not `.../hls/`. See `qencode://docs/gotchas` §6a.
2. **HLS/DASH/`hls_audio` submitted without a `stream[]` array.** A format entry that is only `{"output": "advanced_hls"}` (or the MP4 fields with `output` swapped) is rejected at submit. The portal shows *"Stream object should be specified for HLS or DASH output."* Verified on QA: `transcode_video` with `outputs: [{"output": "advanced_hls"}]` returns `Qencode error 19: Unknown error`. This MCP now rejects that shape at the tool boundary before it hits the API.
   **How to fix:** add a non-empty `stream[]` of objects and put encode params on each stream, not on the format object. Fetch `qencode://recipe/hls_abr` (or `qencode://recipe/audio_outputs` for `hls_audio`). See `qencode://docs/gotchas` §17.
3. **The `query` form field wasn't double-wrapped** as `{"query": {...inner...}}`. (This MCP's client wraps automatically, so it's mostly relevant to direct API callers.)
   **How to fix:** wrap the JSON: `{"query": {"source": "...", "format": [...]}}`. See `qencode://docs/gotchas` §1.
4. **`destination.url` is `s3://<bucket>/…` (no `*.s3.qencode.com` host).** The API treats that as generic S3 and demands `key`/`secret`. This MCP now rejects that shape at the tool boundary.
   **How to fix:** copy `{destination_prefix}/{new filename or folder}` from `list_buckets`. Do not copy a listed object's `destination_url` as dest. See `qencode://docs/gotchas` §6b.

> If you hit error 19, check `stream[]` (HLS/DASH), the `destination.url` trailing slash, and the Media Storage URL shape first — those are the usual culprits. Do **not** treat error 19 as a backend outage until you have compared the payload to the matching recipe.

### Code 21 — token array out of range (`OUT_OF_RANGE`)
**Returned by:** `/v1/status`.
QA docs: *"One or more token array elements are out of the permitted range."*
**Likely cause:** too many `task_tokens` in one call. Historically any **triple
or larger** returned 21 (cap of 2). The backend cap is being raised to **20**
to match `list_jobs`.
**How to fix:** this MCP now POSTs at most 20 tokens per `/v1/status` and, if
21 still comes back, splits the batch into pairs and merges the maps. Direct
API callers should do the same until the raised cap is live.

### Code 22 — queued-task limit exceeded (`ERROR_LIMIT_EXCEEDED`)
**Returned by:** `/v1/create_task` / `/v1/start_encode2`.
**Likely cause:** the account/project has too many jobs queued at once.
**How to fix:** wait for existing queued jobs to start, then retry. Watch them with `list_jobs` (or a single `get_job_status` snapshot) and submit the next job only after earlier jobs finish or error.

## Job-level errors

These appear in the `/v1/status` response (or callback payload) for jobs that **submitted successfully but failed during execution**. The shape is:

```json
{
  "status": "error",                 // or "failed"
  "percent": <N>,
  "error": 1,                        // 0 or 1 — job-level boolean
  "error_description": "...",        // human-readable message
  ...
}
```

The `error` field at this level is a 0/1 boolean (not a code). Inspect `error_description` to understand the failure. Common categories:

### Source download failed
**Symptoms:** error_description mentions "source", "download", "fetch", or "http".
**Likely causes:**
- Source URL is private (S3 bucket policy, presigned URL expired, password-protected HTTP).
- DNS / TLS issues on the customer's hosting.
- HTTP 4xx/5xx from the source server.
**How to fix:** verify the source URL is reachable from a clean network (`curl -I <url>`). For a private external bucket, ask the user for a presigned GET URL with a long expiry, or to copy the file into Media Storage (`download_url_to_bucket` for a public URL). Do not use or ask for embedded credentials (`s3://KEY:SECRET@…`) — this connector rejects them. For TUS uploads, ensure the upload completed successfully before submitting the job.

### Source format unsupported / corrupt
**Symptoms:** error_description mentions "decode", "demux", "invalid input", "unsupported codec", "no streams".
**Likely cause:** the source file is corrupted, partially uploaded, or uses an exotic codec.
**How to fix:** re-encode the source locally with `ffmpeg -i <source> -c copy fixed.mp4` to validate. If ffmpeg can read it, Qencode should too — share the source with support if it still fails.

### Destination upload failed
**Symptoms:** error_description mentions "upload", "destination", "S3", "permission denied", "403".
**Likely causes:**
- Media Storage bucket in the other region (`us-west` copied from a recipe instead of the bucket's `destination_prefix`) — shows as `No such bucket`.
- `permissions` or `storage_class` sent to Qencode S3 (unsupported there).
- Path conflicts (HLS output where `url` points to a file instead of a folder).
**How to fix:** copy `{destination_prefix}/{new filename or folder}` from `list_buckets` and drop `permissions` / `storage_class`; see `qencode://docs/storage`. This connector writes only to Media Storage, so a job for an external bucket (AWS, R2, Azure, FTP) is rejected before submit and never reaches this stage.

### Out of disk / memory
**Symptoms:** error_description mentions "no space", "out of memory", "killed".
**Likely cause:** the input is unusually large or the requested output ladder is unusually wide; the encoder ran out of resources.
**How to fix:** narrow the ladder, lower the resolution cap, or split the work across multiple jobs (e.g. one HLS output + one MP4 output separately, not in one job).

### Stitch sources don't match
**Symptoms:** for jobs using the `stitch` array — error_description mentions "stitch", "incompatible", "different framerate", "different size".
**Likely cause:** the inputs in the stitch list have mismatched properties (framerate, resolution, codec) that prevent concat-style stitching.
**How to fix:** pre-process the inputs to share the same framerate and resolution, or use a re-encoded stitch path (set per-output encoding params instead of `repack`).

### DRM key fetch failed
**Symptoms:** error_description mentions "DRM", "Widevine", "PlayReady", "Fairplay", "key server", "license".
**Likely cause:** wrong `key_id` / `key` / `iv` in the `cenc_drm` or `fps_drm` block, or a key-server URL that's unreachable from Qencode encoders.
**How to fix:** verify keys are correct hex strings (no `0x` prefix, no whitespace). For external key servers, confirm they accept connections from Qencode's IP ranges.

### Download & source errors (specific messages)

Exact `error_description` strings from the download stage and their causes:

| error_description | Cause |
|---|---|
| `An error occurred while processing the video.` | General processing error not covered by a more specific category. Retry once; if it persists, contact support with the job token. |
| `Download error: unable to download the specified source file/URL.` | Source could not be fetched: connection failed/timed out, server returned HTTP error, or transfer speed was too low. Common on stitch jobs when one clip URL is unreachable. Verify the URL is publicly accessible. |
| `Download error: failed to download the source ...` (with additional detail) | HLS source download failure: master playlist, variant playlist, or a media segment could not be fetched; URL points to a media playlist instead of a master playlist; or an encrypted segment could not be decrypted. Details are appended to the message. |
| `Download error: failed to download the file from the specified Google Drive URL.` | Google Drive file is not shared publicly, download quota exceeded, virus-scan confirmation page triggered (large files), or file deleted. |
| `Download error: maximum number of download attempts reached.` | Source URL unreachable or returning errors after all retries. Verify the URL returns the media file directly. |
| `Unsupported media type.` | File downloaded but not recognized as a supported container (MP4, MOV, MKV/WebM, AVI, MPEG, ASF, FLV, MXF, MPEG-TS, OGG, HLS, MP3, AAC, WAV). Common causes: corrupt/truncated file, URL returning an HTML page, or unsupported container. |
| `Error saving video: the output could not be saved to the destination.` | Transcoded output could not be uploaded to any destination: invalid credentials, nonexistent bucket, insufficient permissions, or unreachable storage endpoint. The specific storage error is appended. If multiple destinations are specified and at least one succeeds, the job completes with a warning instead. |

### Encoding pipeline errors (specific messages)

Exact `error_description` strings from the encoding stage:

| error_description | Cause |
|---|---|
| `Video convert error.` | Video stream encoding failed: invalid parameter combination, corrupt video data, or codec/container incompatibility. |
| `Convert audio error.` | Audio conversion to target codec, bitrate, sample rate, or channel layout failed — usually corrupt audio data or unsupported audio codec. |
| `Extract audio error.` | Audio stream could not be extracted — corrupt or truncated audio data in the source. |
| `Join audio error.` | Converted audio segments could not be reassembled into a single track. |
| `Get metadata video error.` | File metadata could not be read — file is corrupt or is not a media file. |
| `Calculate vmaf video error.` | VMAF quality score could not be calculated: reference video analysis failed or comparison itself failed. |
| `Image resize error.` | Extracted thumbnail image could not be resized or re-encoded — corrupt image data. |
| `Image extract error.` | Frame could not be extracted at the requested position — timestamp beyond end of video, or source cannot be seeked reliably. |
| `Video extract frames error.` | Frame analysis for `optimize_bitrate` (per-title encoding) failed while detecting scenes and extracting sample frames. |
| `Video calculate encode params error.` | `optimize_bitrate` could not compute optimized encoding parameters — including when no analyzable frames could be extracted from the source. |
| `Split video error.` | Source could not be segmented for parallel encoding after several fallback strategies — badly corrupt source or container that cannot be split. |
| `Join video error.` | Encoded segments could not be reassembled into a single video stream. |
| `Merge video and audio error.` | Final mux of encoded video, audio tracks, and subtitles into the output container failed. For GIF output, the GIF conversion failed. |
| `Extract video error.` | Video stream could not be extracted from the source file, or the source file could not be accessed for processing. |
| `Repack video error.` | Repack operation (rewrapping streams without re-encoding) failed — most commonly a source stream the target container does not support. |

### Stitching, thumbnails, and subtitle errors (specific messages)

Exact `error_description` strings from these pipeline stages:

| error_description | Cause |
|---|---|
| `Either 'time' or 'frame_number' field must be specified for output 'thumbnail'` | Singular `thumbnail` was submitted without a grab. `start_time` (clip trim) does not count. Set `time` (0.0–1.0 fraction of duration) or `frame_number`. See `qencode://recipe/thumbnails` and `qencode://docs/gotchas` §21. |
| `Stitching thumbnails extract error.` | Thumbnail frames could not be extracted from one of the clips in the `stitch` array. |
| `Stitching error.` | Clips in the `stitch` array could not be concatenated. Common causes: clips have different resolutions, frame rates, or codecs; a clip could not be downloaded (see download errors above); or the stitch operation timed out. |
| `Subtitles convert error.` | Subtitle track could not be converted or embedded — subtitle format unsupported, malformed subtitle file, or incompatibility with the output container. |

## Generic fallback: unknown error code

If the error code isn't in this list, do this:

1. **Check the response body** — Qencode usually includes a `message` or `error_description` alongside the code. That's often more informative than the code itself.
2. **Match category by code range:**
   - 1–10: auth / project / access
   - 11–14, 16, 19, 21–22: request validation
   - 18: queue / capacity limits
   - 30+ (sparse): encoding / runtime issues
3. **Hand it to support** — copy the full request body (with credentials redacted) and the full response. Email support@qencode.com or open an issue at the project portal.
4. **Open a PR against this file** — if you've root-caused it and want to share, add the code here.
