# Qencode Transcoding API — Output Storage

Canonical reference for where Qencode writes encoded outputs. Recipes and `qencode://docs/best-practices` defer to this file. When composing a `query`, consult this doc to pick a `destination` shape.

The `destination` field lives on each entry of `query.format[]`. It can be omitted, set to a single object, or set to an array of objects (fan-out).

## Default: 24-hour temporary Qencode storage

If `destination` is **omitted entirely** for a given format, the output lands in Qencode's temporary storage and is **deleted ~24 hours after the job completes**. The download URL appears in the `/v1/status` response under `statuses[token].videos[]`, `audios[]`, `images[]`, `texts[]`.

Use this for:
- Quick conversions where the user just wants a downloadable link
- One-off previews and demos

**Never** use it for production — files vanish. Whenever you emit a recipe without a `destination`, **explicitly tell the user about the 24-hour expiry** and its limits (deleted ~24h after the job completes, not for production). This disclosure is mandatory, not optional. If the result needs to survive, either ask for a real destination or — only when the user asks or clearly wants durable storage — store it in a bucket (see the intent-gated policy below).

**Never fabricate a `destination` to fill the gap.** If the user hasn't provided a real bucket/URL, do **not** invent one (e.g. `s3://qencode-test-results/…`) — a made-up bucket is rejected by the API, and adding made-up `key`/`secret` only moves the failure to the upload step. The only two correct choices when you have no real destination are: **omit it** (this 24-hour temp storage) or **ask the user** for a real destination plus its credentials.

The schema's `destination.message` field documents this directly: *"If you don't specify destination, your output will be available to download from our servers during 24 hours."*

## Supported storage prefixes

The `destination.url` prefix selects the backend:

| Prefix | Storage type | Notes |
|---|---|---|
| `s3://` | Any S3-compatible (Qencode S3, AWS S3, Google Cloud Storage, Cloudflare R2, DigitalOcean Spaces, Backblaze B2 via S3-compat endpoint, etc.) | Most common |
| `b2://` | Backblaze B2 (native API) | Use `s3://` instead if you want one config for B2 + others |
| `azblob://` | Azure Blob Storage | |
| `ftp://` / `ftps://` | FTP server (TLS optional) | Use `is_passive`, `use_tls`, `tcp_port` |
| `sftp://` | FTP over SSH | Use `tcp_port` |
| `https://` (with `?X-Amz-Signature=…`) | Presigned S3 PUT URL | No `key`/`secret` needed or used; auto-detected by query param |

## Path vs folder semantics by output type

The `url` value is interpreted differently depending on `format[].output`:

| Output type | `url` should be |
|---|---|
| `mp4`, `webm`, `mp3`, `flac`, `gif`, `thumbnail`, `vmaf`, `waveform` | full path **including filename and extension** |
| `advanced_hls`, `advanced_dash`, `webm_dash` | folder **prefix, without a trailing `/`** (master playlist + segments land underneath) |
| `thumbnails` | folder **prefix, without a trailing `/`** (multiple images + `.vtt` land here) |
| `speech_to_text`, `video_intelligence` | folder **prefix, without a trailing `/`** (transcript / VI JSON files) |
| `metadata` | full path including filename |

> **Never end `destination.url` with a trailing `/`.** The API rejects a URL that
> ends in `/` at **submit time** — the job fails synchronously. This MCP surfaces
> it as the opaque `Qencode error 19: Unknown error`; the portal shows the real
> message *"Field destination URL: must not end with a slash '/'"*. This applies to
> **every** output type, including the folder ones above: give the folder prefix
> **without** the trailing slash (e.g. `s3://us-west.s3.qencode.com/yourbucket/hls`,
> **not** `.../hls/`). The encoder appends the generated filenames under that prefix.

## Per-param compatibility matrix

Not every `destination` param works for every backend. Including unsupported params can fail the upload step.

| Param | Qencode S3 | AWS S3 | Cloudflare R2 | DO Spaces / GCS / other s3:// | Backblaze B2 (b2://) | Azure Blob | FTP / SFTP |
|---|---|---|---|---|---|---|---|
| `key` | omit | required | required | required | required | required (storage account) | required (username) |
| `secret` | omit | required | required | required | required | required | required (password) |
| `permissions` | unsupported | supported | unsupported | supported | unsupported | n/a | n/a |
| `storage_class` | unsupported | AWS-only | unsupported | unsupported | unsupported | n/a | n/a |
| `cache_control` | supported | supported | supported | supported | supported | supported | n/a |
| `is_passive` | n/a | n/a | n/a | n/a | n/a | n/a | FTP only |
| `use_tls` | n/a | n/a | n/a | n/a | n/a | n/a | FTP only |
| `tcp_port` | n/a | n/a | n/a | n/a | n/a | n/a | supported |
| `udp_port` | n/a | n/a | n/a | n/a | n/a | n/a | rare |

> The schema describes `permissions` as "For S3 only" — that wording is misleading. It works on most S3-compatible backends but **not** Qencode S3 or Cloudflare R2.

> **Presigned S3 PUT URLs** (auto-detected by `X-Amz-Signature` in the URL) do not use `key` or `secret` at all — omit them entirely. They are ignored even if provided; no dummy values are needed.

## Examples per provider

### Qencode-managed S3 (recommended default for Qencode customers)

```json
"destination": {
  "url": "s3://eu-central.s3.qencode.com/yourbucket/output.mp4"
}
```

The host is **`s3://<region>.s3.qencode.com/<bucket>/<key>`**. `<region>` is the bucket's region from `list_buckets` / `create_bucket` — `us-west` or `eu-central`. Recipe snippets often show `us-west` as a concrete example; that is **not** a default. Copying it (or copying the region out of a `*.media-storage.<region>.qencode.com` source URL) when the bucket lives in the other region encodes successfully and then fails at save with a misleading `No such bucket` (the encoder looks the bucket up in the wrong region's backend; the error may mention `b2://`).

**Wrong** — short form, rejected at submit (`key`/`secret` required):
```json
"destination": { "url": "s3://yourbucket/output.mp4" }
```

No credentials needed on the regional form — Qencode S3 is authenticated implicitly via the project that owns the API key. No `permissions`, no `storage_class`.

### AWS S3

```json
"destination": {
  "url": "s3://us-east-1.amazonaws.com/yourbucket/output.mp4",
  "key": "AKIA...",
  "secret": "...",
  "permissions": "public-read",
  "storage_class": "STANDARD"
}
```

`permissions` accepts AWS canned ACLs: `private`, `public-read`, `authenticated-read`, `bucket-owner-read`, etc. `storage_class` accepts `STANDARD`, `REDUCED_REDUNDANCY`, `STANDARD_IA`, `ONEZONE_IA`, `INTELLIGENT_TIERING`, `GLACIER`, `DEEP_ARCHIVE`.

### Cloudflare R2

```json
"destination": {
  "url": "s3://<account-id>.r2.cloudflarestorage.com/yourbucket/output.mp4",
  "key": "...",
  "secret": "..."
}
```

R2 uses the S3-compatible API but rejects `permissions` and `storage_class`. Object visibility is controlled at the bucket level in the Cloudflare dashboard.

### DigitalOcean Spaces (and other generic S3-compatible)

```json
"destination": {
  "url": "s3://nyc3.digitaloceanspaces.com/yourspace/output.mp4",
  "key": "...",
  "secret": "...",
  "permissions": "public-read"
}
```

### Backblaze B2 (native)

```json
"destination": {
  "url": "b2://yourbucket/output.mp4",
  "key": "...",
  "secret": "..."
}
```

You can also use Backblaze via `s3://` with their S3-compatible endpoint — pick whichever your tooling already authenticates against.

### Azure Blob Storage

```json
"destination": {
  "url": "azblob://yourcontainer/output.mp4",
  "key": "yourstorageaccount",
  "secret": "..."
}
```

### FTP

```json
"destination": {
  "url": "ftp://ftp.example.com/path/output.mp4",
  "key": "username",
  "secret": "password",
  "is_passive": 1,
  "use_tls": 0,
  "tcp_port": 21
}
```

### FTPS (FTP over TLS)

```json
"destination": {
  "url": "ftps://ftp.example.com/path/output.mp4",
  "key": "username",
  "secret": "password",
  "is_passive": 1,
  "use_tls": 1,
  "tcp_port": 990
}
```

### SFTP

```json
"destination": {
  "url": "sftp://example.com/path/output.mp4",
  "key": "username",
  "secret": "password",
  "tcp_port": 22
}
```

### Presigned S3 PUT URL (credential-free)

```json
"destination": {
  "url": "https://nyc3.digitaloceanspaces.com/yourspace/output.mp4?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Signature=..."
}
```

Auto-detected when the URL scheme is `http://` or `https://` **and** the URL contains the `X-Amz-Signature` query parameter. No `key`, `secret`, or additional storage type field is needed — they are ignored even if provided; do not add dummy values.

Use this when the user provides a presigned S3 PUT URL from any S3-compatible service (AWS S3, DigitalOcean Spaces, Cloudflare R2, etc.) — storage credentials never appear in the transcoding task.

## Fan-out: multiple destinations for one output

`destination` is `object or array of objects`. Pass an array to copy the encoded asset to several places at once — useful for cross-region replication, primary + backup, or vendor diversification.

```json
"destination": [
  { "url": "s3://us-west.s3.qencode.com/primary/output.mp4" },
  {
    "url": "s3://us-east-1.amazonaws.com/backup/output.mp4",
    "key": "AKIA...",
    "secret": "...",
    "permissions": "private"
  }
]
```

Every destination in the array receives the same bytes. Different destinations can use different providers and different param sets — each is validated independently.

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
| `list_buckets()` | List buckets: `name`, `region` (`us-west` / `eu-central`), `created_at`, `public`. |
| `create_bucket(name, region)` | Create a bucket. `name` = 6–63 lowercase chars (letters/digits/hyphens); CDN provisioning is async, so it may not appear in `list_buckets` immediately. |
| `list_objects(bucket, prefix?, continuation_token?)` | Browse objects (`key`, `size`, `last_modified`). Page with the returned `next_token`. |
| `get_download_url(bucket, key, expires?)` | Presigned GET URL, valid for `expires` seconds (clamped 300–600 s ≈ 5–10 min). Always short-lived — not a permanent link. |
| `download_url_to_bucket(source_url, bucket, key)` | Server-side ingest of a public `http(s)` URL into the bucket, no transcoding. |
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
  `s3://<region>.s3.qencode.com/<bucket>/<key>` with no credentials.

### Download URLs are always presigned and short-lived

`get_download_url` returns a **presigned** GET URL that stops working at
`expires_at` (`expires`, clamped 300–600 s ≈ 5–10 min, controls the lifetime).
This is the case for **every** bucket, regardless of its `public` flag — the
tool never returns a permanent link. If the user needs a lasting URL, re-issue
the call when it expires.

#### A freshly created bucket reports `public: false` transiently

A just-created bucket first appears with `public: false` and flips to
`public: true` within a few seconds up to ~a minute, as the CDN endpoint finishes
provisioning. So the `public` value read immediately after `create_bucket` — or
from a `list_buckets` call right after — is **not stable**; don't cache it. (This
does not affect `get_download_url`, which always returns a presigned, expiring
URL either way.)

### `download_url_to_bucket` is synchronous

Unlike a transcoding job, this is a blocking server-side transfer: the response
arrives only after the whole file is fetched and re-uploaded, and there is **no
task token or progress** to poll. It must finish within the presigned upload
window (~10 min) and is size-capped server-side, so reserve it for small/medium
assets. The source must be a public `http(s)` URL (redirects and 4xx/5xx fail);
an existing object at `key` is **overwritten**.

### Error codes (bucket tools)

Errors surface as a message carrying the portal's top-level `code`:

| `code` | Op(s) | Meaning / fix |
|---|---|---|
| `invalid_bucket_name` | `create_bucket` | Name breaks `^[a-z0-9][a-z0-9-]{4,61}[a-z0-9]$` (6–63, lowercase, no `_`). Fix the name; don't retry as-is. |
| `bucket_conflict` | `create_bucket` | Name already taken by another account. Choose a different name. (Owning it yourself returns `status: "exists"`, not an error.) |
| `bucket_not_found` | `list_objects`, `get_download_url`, `download_url_to_bucket` | No such bucket for this account. Check `list_buckets`. |
| `storage_not_ready` | all | Storage not provisioned yet (`inprogress`) or disabled. Tell the user to enable/await Media Storage; retrying immediately won't help. |

`create_bucket` provisions the CDN endpoint asynchronously — a new bucket is
usually usable within seconds but may lag in `list_buckets`; poll it to confirm.
During that same async window the bucket reports `public: false` and then flips
to `public: true` (see "A freshly created bucket reports `public: false`
transiently" above) — don't treat the immediately-post-creation `public` value
as final.
`list_objects` returns up to ~1000 objects per call and sets `is_truncated` +
`next_token` when more exist.

## Schema pointers

Read in `qencode://schema/digest`:
- `start_encode2.query.format[].destination` — destination object
- `start_encode2.query.format[].destination.url` — prefix list and path-vs-folder rules
- `start_encode2.query.format[].destination.cache_control` — full directive reference

## When to consult this doc

Read this file (or the relevant per-provider section) any time the user mentions:
- where outputs should land
- a specific cloud provider (AWS, R2, B2, Azure, GCS, DigitalOcean, …)
- public-vs-private access, ACLs, storage class
- cache headers / CDN settings
- copying to multiple buckets / regions
