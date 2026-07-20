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
**How to fix (MCP):** retry — `wait_for_job` re-derives each poll. For other tools, call again; reconnect if the OAuth access token itself expired.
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

### Code 19 — undocumented / generic "request rejected at submit"
**Returned by:** `/v1/start_encode2`.
Code 19 is **not in the published error table** (which ends at 14 `ERROR_FIELD_REQUIRED`). It's an opaque catch-all the backend returns for a request it rejects synchronously at submit, surfaced by this MCP as `Qencode error 19: Unknown error`. Two distinct causes have been observed:

1. **`destination.url` ends with a trailing `/`** (most common in practice). The backend rejects it — the portal shows the real message *"Field destination URL: must not end with a slash '/'"*. Affects every output type, including folder outputs (`advanced_hls`, `advanced_dash`, `thumbnails`, `speech_to_text`).
   **How to fix:** strip the trailing slash — use `.../hls`, not `.../hls/`. See `qencode://docs/gotchas` §6a.
2. **The `query` form field wasn't double-wrapped** as `{"query": {...inner...}}`. (This MCP's client wraps automatically, so it's mostly relevant to direct API callers.)
   **How to fix:** wrap the JSON: `{"query": {"source": "...", "format": [...]}}`. See `qencode://docs/gotchas` §1.

> If you hit error 19, check the `destination.url` trailing slash first — it's the usual culprit. Other unlisted codes: please report them.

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
**How to fix:** verify the source URL is reachable from a clean network (`curl -I <url>`). For S3, use embedded credentials (`s3://KEY:SECRET@bucket/path`) or a presigned URL with a long expiry. For TUS uploads, ensure the upload completed successfully before submitting the job.

### Source format unsupported / corrupt
**Symptoms:** error_description mentions "decode", "demux", "invalid input", "unsupported codec", "no streams".
**Likely cause:** the source file is corrupted, partially uploaded, or uses an exotic codec.
**How to fix:** re-encode the source locally with `ffmpeg -i <source> -c copy fixed.mp4` to validate. If ffmpeg can read it, Qencode should too — share the source with support if it still fails.

### Destination upload failed
**Symptoms:** error_description mentions "upload", "destination", "S3", "permission denied", "403".
**Likely causes:**
- Wrong `key`/`secret` on the destination object.
- Bucket doesn't exist or the IAM/key lacks `s3:PutObject`.
- `permissions` value rejected by the target provider (see `qencode://docs/storage` — Qencode S3 and Cloudflare R2 don't accept `permissions`).
- Path conflicts (HLS output where `url` points to a file instead of a folder).
**How to fix:** check `qencode://docs/storage` for the per-provider compatibility matrix. Use `aws s3 cp` (or equivalent) with the same credentials to verify the destination is writable.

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

## Generic fallback: unknown error code

If the error code isn't in this list, do this:

1. **Check the response body** — Qencode usually includes a `message` or `error_description` alongside the code. That's often more informative than the code itself.
2. **Match category by code range:**
   - 1–10: auth / project / access
   - 11–14: request validation
   - 15–29 (sparse): request shape / wrapping issues
   - 30+ (sparse): encoding / runtime issues
3. **Hand it to support** — copy the full request body (with credentials redacted) and the full response. Email support@qencode.com or open an issue at the project portal.
4. **Open a PR against this file** — if you've root-caused it and want to share, add the code here.
