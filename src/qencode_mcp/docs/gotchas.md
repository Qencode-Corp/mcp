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

`/v1/start_encode2` returns a `status_url` that targets a specific master host (e.g. `https://<master-host>.qencode.com/v1/status`). The docs note: "always get job status using the endpoint specified as last value returned in `status_url`."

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
- S3 URL with embedded credentials: `s3://KEY:SECRET@bucket/path/video.mp4`
- TUS upload reference: `tus:<file_uuid>` after a direct upload via `/v1/upload_file`
- Stitch list: use the top-level `stitch` array instead of `source` to concatenate multiple inputs.

## 6. Output storage — see `qencode://docs/storage`

Everything about `destination` (per-provider params, omitted-destination behavior, fan-out, cache headers) is in `qencode://docs/storage`. The three most-common pitfalls to remember:

- Omitting `destination` puts outputs in **24-hour temp storage** — files vanish.
- The `permissions` field is documented as "S3 only" but is **rejected by Qencode S3 and Cloudflare R2**. Don't include it for those backends.
- **`destination.url` must NOT end with a trailing `/`** — see §14 below.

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

## 7. `encoder_version: 2` is the right default

`query.encoder_version` accepts `1` or `2`. **Always set `2`** unless the user explicitly needs a V1-only feature (notably VMAF and stitching). V1 has caused audio-out-of-sync output in production and lacks per-title encoding, AV1, and advanced HLS/DASH packaging. See `qencode://docs/best-practices` §1.

`transcode_video` sets `encoder_version` automatically when omitted. `start_encode2_raw` does not — the agent must add it.

## 8. V2-only outputs fail cryptically without `encoder_version: 2`

Several newer outputs (`smart_thumbnail`, `ai_detection`, `video_intelligence`, `m4a`, …) require **encoder v2**. If `encoder_version` is omitted on a `start_encode2_raw` job, the worker often dies during encoding with:

```
Bad output format 'smart_thumbnail'
```

The format name is valid — the v1 encoder simply doesn't implement it. Use `transcode_video` (auto-injects v2) or set `"encoder_version": 2` explicitly in `start_encode2_raw`.

## 9. Polling cadence

The `/v1/status` endpoint is rate-limited per project. The `qencode-mcp` `wait_for_job` tool polls at a **fixed** interval (`poll_interval`, default 5s, floored at 1s) until the job reaches a terminal state, the `timeout_seconds` deadline passes, or the `MAX_POLLS` ceiling (720 iterations ≈ 1h at the 5s default) is hit. It does **not** ramp the interval up over time — if you want a longer cadence for very long jobs, pass a larger `poll_interval`. If you poll `/v1/status` yourself, keep a comfortable interval (≥5s) to stay under the rate limit.

## 10. Callbacks fire on each subtask only if you ask

`callback_url` alone fires once when the whole job finishes. To get per-format-output callbacks (useful for ABR ladders where individual renditions complete at different times), set `use_subtask_callback: 1`.

## 11. In-flight `/v1/status` may return `null` output arrays

While a job is queued or processing, `images`, `videos`, `audios`, `texts`, and `warnings` often arrive as JSON `null` instead of `[]`. The MCP server normalises those to empty arrays before returning status to clients — slow outputs like `smart_thumbnail` can take tens of seconds, so mid-poll snapshots with `null` arrays are normal upstream.

## 12. VMAF needs two URLs — `source` and `distorted`

VMAF compares a **reference** video against a **distorted** (encoded/degraded) version. Both are required:

- `query.source` — the original / reference clip
- `format[].distorted` — the encoded version to score (separate URL, not a second `source`)

Omitting `distorted` fails with `Field distorted must be not empty`. VMAF also requires `encoder_version: 1` (`transcode_video` picks v1 automatically when any output is `vmaf`). See `qencode://recipe/vmaf_quality`.

## 13. Video Intelligence uses `mode`, not `features`

The analysis type is `format[].mode`, one of: `description`, `categorization`, `moderation`, `search`, `custom`. There is no `features` array — agents often invent `features: ["description"]`, which the API rejects.

Requires `encoder_version: 2`. `source` must be `https://` (not `s3://` or `tus:`).

**Duration limits (enforced by API — check before submit):**

| Mode | Minimum | Maximum |
|------|---------|---------|
| `description`, `categorization`, `moderation`, `custom` | **10 seconds** | 2 hours |
| `search` | **4 seconds** | 4 hours |

Clips below the minimum (e.g. `sample-5s.mp4` at ~5.8 s with `mode: description`) fail with the generic `Unable to process video file` — not a clear “too short” message. Run a `metadata` job or ask the user for duration; refuse/warn instead of submitting. See `qencode://recipe/video_intelligence`.
