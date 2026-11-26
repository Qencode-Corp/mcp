# Qencode Transcoding API — Output Storage

Canonical reference for where Qencode writes encoded outputs. Recipes and `qencode://docs/best-practices` defer to this file. When composing a `query`, consult this doc to pick a `destination` shape.

The `destination` field lives on each entry of `query.format[]`. It can be omitted, set to a single object, or set to an array of objects (fan-out).

## Default: 24-hour temporary Qencode storage

If `destination` is **omitted entirely** for a given format, the output lands in Qencode's temporary storage and is **deleted ~24 hours after the job completes**. The download URL appears in the `/v1/status` response under `statuses[token].videos[]`, `audios[]`, `images[]`, `texts[]`.

Use this for:
- Quick conversions where the user just wants a downloadable link
- One-off previews and demos

**Never** use it for production — files vanish. Whenever you emit a recipe without a `destination`, **explicitly tell the user about the 24-hour expiry** and its limits (deleted ~24h after the job completes, not for production). This disclosure is mandatory, not optional. If the result needs to survive, store it in Media Storage — only when the user asks or clearly wants durable storage — store it in a bucket (see the intent-gated policy below).

**Never fabricate a `destination` to fill the gap.** If the user hasn't named a Media Storage bucket, do **not** invent one (e.g. `s3://qencode-test-results/…`) — a made-up bucket is rejected. The only two correct choices when you have no real destination are: **omit it** (this 24-hour temp storage) or pick / create a Media Storage bucket when the user asks for durable storage (see the intent-gated policy below).

The schema's `destination.message` field documents this directly: *"If you don't specify destination, your output will be available to download from our servers during 24 hours."*

## Only Qencode Media Storage destinations (this connector)

The Qencode API itself can write to AWS S3, Cloudflare R2, Backblaze B2, Azure
Blob, FTP / SFTP and presigned PUT URLs, with `key` / `secret` on the
destination. **This connector does not.** `transcode_video` and
`start_encode2_raw` accept a `destination` only when every `destination.url`
is a Qencode Media Storage URL (`s3://<region>.s3.qencode.com/<bucket>/…`,
copied from `list_buckets` / `create_bucket`) with **no** `key` or `secret`.
Anything else comes back as a normal tool result with `error` and the job is
not submitted. Reasons:

- Storage credentials would pass through the chat and the AI provider's logs.
- A prompt injection could otherwise send the user's output to a bucket it
  controls.

When the user wants the output in their own cloud or on an FTP server:

1. Encode into Media Storage (or temp storage) here.
2. Tell the user to copy the files from there with their own tools, or to
   submit that job in the Qencode portal or directly against the API, where
   their own storage credentials stay with them.

Do **not** ask the user for storage keys, secrets or FTP passwords, and do not
retry with a presigned PUT URL or a different provider — they are rejected the
same way.

## Path vs folder semantics by output type

The `url` value is interpreted differently depending on `format[].output`:

| Output type | `url` should be |
|---|---|
| `mp4`, `webm`, `mp3`, `flac`, `gif`, `thumbnail`, `vmaf`, `waveform`, `metadata`, `ai_detection` | full path **including filename and extension** |
| `advanced_hls`, `advanced_dash`, `webm_dash` | folder **prefix, without a trailing `/`** (master playlist + segments land underneath) |
| `thumbnails` | folder **prefix, without a trailing `/`** (multiple images + `.vtt` land here) |
| `speech_to_text`, `video_intelligence` | folder **prefix, without a trailing `/`** (transcript / VI JSON files) |

> **Never end `destination.url` with a trailing `/`.** The API rejects a URL that
> ends in `/` at **submit time** — the job fails synchronously. This MCP surfaces
> it as the opaque `Qencode error 19: Unknown error`; the portal shows the real
> message *"Field destination URL: must not end with a slash '/'"*. This applies to
> **every** output type, including the folder ones above: give the folder prefix
> **without** the trailing slash (e.g. `s3://us-west.s3.qencode.com/yourbucket/hls`,
> **not** `.../hls/`). The encoder appends the generated filenames under that prefix.

## Media Storage destination

```json
"destination": {
  "url": "s3://eu-central.s3.qencode.com/yourbucket/output.mp4"
}
```

The host is **environment-specific** (`s3.qencode.com` / `s3-qa` / `s3-stage`).
Copy `{destination_prefix}/{new filename or folder}` from `list_buckets` /
`create_bucket` — do not assemble the host. Dest is always a **new** path
(docs: "url of the output to be created"; portal bulk UI: a distinct output
filename so files do not overwrite each other). Do **not** copy a listed
object's `destination_url` as dest — that is the existing file's read address
(often the source). Folder outputs (HLS/DASH, STT, VI, thumbnails) need
`{destination_prefix}/folder` with no trailing slash.
This MCP checks dest **before submit**: the bucket must appear in
`list_buckets`, the URL must start with that bucket's `destination_prefix`,
and a file dest whose exact key already exists is refused (pick a new
filename). Folder dests are prefix-only — S3 has no directories, so a
"folder" is not required to exist. A private `s3://` source / stitch /
`distorted` / subtitle / `logo.source` is checked the other way: missing
object → refused (the encoder would fail the download). `cdn_url` (https)
cannot use that HEAD check.
Recipe snippets often show `us-west` as a concrete example; that is **not** a
default. Copying it (or copying the region out of a
`*.media-storage.<region>.qencode.com` source URL) when the bucket lives in the
other region encodes successfully and then fails at save with a misleading
`No such bucket`.

Inputs the encoder fetches (`source`, `stitch[].url`, `distorted`, subtitle
files, `logo.source`, `media_prompt`) use `cdn_url` when the bucket is public
and `destination_url` when private. Video Intelligence is https-only: public
`cdn_url`, never a private `s3://` object. Every `http(s)` input gets the same
SSRF check as `source` (no loopback, private or cloud-metadata hosts).

**Wrong** — short form, rejected at submit:
```json
"destination": { "url": "s3://yourbucket/output.mp4" }
```

No credentials on the regional form — Qencode S3 is authenticated implicitly via the project that owns the API key. No `permissions`, no `storage_class`.

## Fan-out: multiple destinations for one output

`destination` is `object or array of objects`. An array copies the encoded
asset to several Media Storage locations at once (e.g. two buckets in
different regions). Every entry must be a Media Storage URL.

```json
"destination": [
  { "url": "s3://us-west.s3.qencode.com/primary/output.mp4" },
  { "url": "s3://eu-central.s3.qencode.com/backup/output.mp4" }
]
```

## CDN-friendly headers (`cache_control`)

Set browser/CDN cache TTLs at upload time (avoids a per-object PUT after encoding):

```json
"destination": {
  "url": "s3://us-west.s3.qencode.com/yourbucket/output.mp4",
  "cache_control": "public, max-age=31536000, immutable"
}
```

Common patterns:
- HLS/DASH manifests: `"public, max-age=10"` (short TTL — playlists update)
- HLS/DASH segments and MP4 outputs: `"public, max-age=31536000, immutable"` (segments are content-addressed; never change)
- Private content: `"private, no-store"`

## Managing Qencode Media Storage via MCP tools

Beyond picking a `destination` for a job, this server exposes tools to manage
Qencode Media Storage buckets directly. Buckets are **account-level** (shared by
the account's projects), served over an S3-compatible gateway plus a CDN.

| Tool | What it does |
|---|---|
| `list_buckets()` | List buckets: `name`, `region`, `created_at`, `public`, `destination_prefix`, `cdn_origin` (public only). |
| `create_bucket(name, region)` | Create a bucket. Returns `destination_prefix`; `cdn_origin` only if already public. CDN provisioning is async. |
| `list_objects(bucket, prefix?, continuation_token?)` | Browse objects (`key`, `size`, `last_modified`, `extension`, `destination_url`, `cdn_url` when public) plus bucket `region` / `public`. Page with `next_token`. |
| `get_download_url(bucket, key, expires?)` | Presigned GET URL, 300–600 s. Download a private file, feed `fetch_job_result`, or play a private `.mp4` / `.webm` in `open_player` when there is no `cdn_url`. Not for HLS/DASH. Unknown bucket or missing key returns `{error}` (not an MCP error). |
| `download_url_to_bucket(source_url, bucket, key)` | Server-side ingest of a public `http(s)` URL into the bucket, no transcoding. Unknown bucket: `{status: "bucket_not_found"}`. Occupied key: `{status: "object_exists"}` — does not overwrite. |
| `fetch_job_result(url)` | Read a completed job's **result file** (VI/STT/vmaf/metadata/ai_detection JSON, transcripts, subtitles) server-side and return it inline. `https://` text/JSON only; for an `s3://` object call `get_download_url` first. See `qencode://docs/gotchas` §15. |

Notes:
- **Bucket creation is intent-gated.** Create or pick a bucket only when the
  user explicitly asks to store the output in a bucket, or context clearly
  shows they want to keep the result long-term / avoid the 24-hour temp-storage
  expiry ("archive this", "keep it", "I'll need it later"). A transcoding
  request that merely lacks a destination — or a vague "save it" / "I have no
  bucket" — is NOT such a cue: use temp storage and disclose it (see top of
  this doc). Don't provision account-level buckets the user didn't ask for.
- These tools ride on the caller's existing MCP authorization — no separate
  storage consent/scope. They resolve to the organization owner's storage
  credential server-side; the MCP process never sees an S3 access key.
- All bucket management (`list_buckets` / `create_bucket` / `list_objects`) is
  executed by the Qencode portal; only presigned URLs cross back to the client.
- To store a *transcoded* result, prefer a job `destination` (top of this doc).
  Use `download_url_to_bucket` only to copy an existing asset in as-is.
- A bucket created here is usable as a job `destination` via
  `{destination_prefix}/{new filename or folder}`, with no credentials.
  Do not assemble the S3 host. Do not copy a listed file's `destination_url`
  as dest (that is the existing object, for reading as `source`).

### Download URLs are always presigned and short-lived

`get_download_url` returns a **presigned** GET URL that stops working at
`expires_at` (`expires`, clamped 300–600 s ≈ 5–10 min, controls the lifetime).
This is the case for **every** bucket, regardless of its `public` flag — the
tool never returns a permanent link. A lasting link to watch or share a public
object is `cdn_url` from `list_objects`: `{cdn_origin}/{key}`. A private
progressive file (`.mp4` / `.webm`, no `cdn_url`) is played by passing this
URL to `open_player`. Do not append anything to it — an extra query parameter
breaks the signature. Do not pass it to `open_player` for HLS/DASH. The same
URL also downloads a private file and feeds `fetch_job_result`.

### A bucket created by `create_bucket` ends up public

`create_bucket` has no visibility option, and the bucket it creates settles as
**public**: every object in it is readable over the CDN by anyone holding its
URL, with no sign-in. Tell the user this before anything confidential goes in,
and point them at the Qencode portal — that is the only place bucket visibility
is changed.

The `public` flag is **not stable right after creation**. A just-created bucket
first appears with `public: false` and flips to `public: true` within a few
seconds up to ~a minute, as the CDN endpoint finishes provisioning. So the value
read immediately after `create_bucket` — or from a `list_buckets` call right
after — reflects the provisioning window, not the end state; don't cache it and
don't report it to the user as "private". (This does not affect
`get_download_url`, which always returns a presigned, expiring URL either way.)

### `download_url_to_bucket` is synchronous

Unlike a transcoding job, this is a blocking server-side transfer: the response
arrives only after the whole file is fetched and re-uploaded, and there is **no
task token or progress** to poll. It must finish within the presigned upload
window (~10 min) and is size-capped server-side, so reserve it for small/medium
assets. The source must be a public `http(s)` URL (redirects and 4xx/5xx fail);
an existing object at `key` is **refused** (`status: "object_exists"`) — pick a
new key. This tool does not overwrite. The result has no URL. After
`status: "uploaded"`, copy `cdn_url` from `list_objects`. If the bucket has
no CDN URL yet, call `get_download_url` and use that presigned URL. Do not
assemble one from the bucket name or `destination_prefix`.

### Error codes (bucket tools)

Errors surface as a message carrying the portal's top-level `code`:

| `code` | Op(s) | Meaning / fix |
|---|---|---|
| `invalid_bucket_name` | `create_bucket` | Name breaks `^[a-z0-9][a-z0-9-]{4,61}[a-z0-9]$` (6–63, lowercase, no `_`). Fix the name; don't retry as-is. |
| `bucket_conflict` | `create_bucket` | Returned as `{status: "bucket_conflict", error: "..."}` (not an MCP error) when another account owns the name. Choose a different name. Owning it yourself returns `status: "exists"`. |
| `bucket_not_found` | `list_objects` | No such bucket for this account. Check `list_buckets`. |
| `bucket_not_found` | `get_download_url`, `download_url_to_bucket` | Same cause, returned as `{error: "..."}` (not an MCP error). Call `list_buckets` and retry with a listed name; do not retry the same name. |
| *(occupied key)* | `download_url_to_bucket` | `{status: "object_exists"}` — pick a new key. This tool does not overwrite. |
| *(missing key)* | `get_download_url` | `{error: "..."}` — call `list_objects` and retry with a listed key. |
| `storage_not_ready` | all | Storage not provisioned yet (`inprogress`) or disabled. Tell the user to enable/await Media Storage; retrying immediately won't help. |

`create_bucket` provisions the CDN endpoint asynchronously — a new bucket is
usually usable within seconds but may lag in `list_buckets`; poll it to confirm.
During that same async window the bucket reports `public: false` and then flips
to `public: true` (see "A bucket created by `create_bucket` ends up public"
above) — don't treat the immediately-post-creation `public` value as final, and
don't describe a new bucket as private on the strength of it.
`list_objects` returns up to ~1000 objects per call and sets `is_truncated` +
`next_token` when more exist.

## Schema pointers

Read in `qencode://schema/digest`:
- `start_encode2.query.format[].destination` — destination object
- `start_encode2.query.format[].destination.url` — path-vs-folder rules
- `start_encode2.query.format[].destination.cache_control` — full directive reference

## When to consult this doc

Read this file any time the user mentions:
- where outputs should land
- a specific cloud provider (AWS, R2, B2, Azure, GCS, FTP, …) — this connector writes only to Media Storage; see above
- public-vs-private access
- cache headers / CDN settings
- copying to multiple buckets / regions
