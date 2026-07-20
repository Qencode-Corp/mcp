---
recipe: video_intelligence
title: Video Intelligence — describe, categorize, moderate, search
when_to_use: User wants to understand video content (description, categories, moderation verdict, custom Q&A, or visual/audio search) without manually watching the full file.
output_count: 1 format block per analysis mode
needs_destination: optional (folder path; defaults to 24-hour temp storage — warn the user)
based_on: content/tutorials/transcoding/video-intelligence.md
---

# Recipe — Video Intelligence

Adds AI analysis of video content. Modes: **description**, **categorization**, **moderation**, **custom** (user prompt), **search** (find moments matching a query).

> **Source restriction:** `source` must be an **https://** URL (not `s3://` or `tus:`) for Video Intelligence outputs.

> **`destination` is OPTIONAL.** The `s3://…/yourbucket/vi/` URL in every
> example below is a **placeholder** — do NOT copy it verbatim and do NOT
> fabricate a bucket the user never gave. If the user supplies no destination,
> **omit the `destination` field entirely**: the result lands in default
> 24-hour temp storage (warn the user it is temporary). Submitting a
> placeholder/invalid bucket produces a rejected job.

## Source requirements — check BEFORE submitting

Qencode enforces duration/resolution limits per mode. If the clip is too short,
the API often returns the misleading error `Unable to process video file` (not
“duration too short”). **Do not submit** until the source meets the limits below.

| Mode | Min duration | Max duration | Max size | Resolution | Aspect ratio |
|------|-------------|-------------|----------|------------|--------------|
| `description`, `categorization`, `moderation`, `custom` | **10 s** | 2 h | 2 GB | 360×360 – 5184×2160 | 1:1 – 2.4:1 |
| `search` | **4 s** | 4 h | 4 GB | 360×360 – 5184×2160 | 1:1 – 2.4:1 |

**Agent workflow when the user shares a video URL:**

1. If duration is unknown, run a quick `metadata` job on the same `https://`
   source (`qencode://recipe/video_metadata`) or use duration the user stated.
2. Compare duration to the table for the chosen `mode`.
3. If too short — **tell the user explicitly** (e.g. “Video Intelligence
   `description` needs at least **10 seconds**; your clip is ~5.8 s. Use a
   longer source, pick `mode: search` (min 4 s), or trim/concat to reach 10 s.”)
   and do **not** submit `video_intelligence` yet.
4. Common pitfall: `sample-5s.mp4` (~5.8 s) fails for `description` but works
   for many other outputs (`ai_detection`, `smart_thumbnail`, etc.).

Smoke-test source that works on QA for `description`: Jellyfin HDR10 clip
(~30 s) — `https://repo.jellyfin.org/test-videos/HDR/HDR10/HEVC/Test%20Jellyfin%201080p%20HEVC%20HDR10%203M.mp4`

## Description mode

```json
{
  "query": {
    "source": "https://example.com/input.mp4",
    "encoder_version": 2,
    "format": [
      {
        "output": "video_intelligence",
        "mode": "description",
        "destination": {
          "url": "s3://us-west.s3.qencode.com/yourbucket/vi"
        }
      }
    ]
  }
}
```

Default result file: `description.json`. Shape: `{"description": "…"}`.

## Categorization mode

```json
{
  "output": "video_intelligence",
  "mode": "categorization",
  "categories": ["Sports", "Nature", "Vlogs"],
  "result_name": "categories.json",
  "destination": { "url": "s3://us-west.s3.qencode.com/yourbucket/vi" }
}
```

Omit `categories` to use Qencode default category list. Result file shape:
`{"categories": [{"name": "Animation", "rating": 0.9}, …]}` — an array of
objects (each a `name` plus a 0–1 `rating`), **not** a flat list of strings.

## Content moderation mode

```json
{
  "output": "video_intelligence",
  "mode": "moderation",
  "violation_reasons": ["Dangerous Acts", "Graphic Violence", "Hate Speech"],
  "destination": { "url": "s3://us-west.s3.qencode.com/yourbucket/vi" }
}
```

Omit `violation_reasons` for defaults. Result: `{"violates": true|false, "reasons": ["…"]}`.

## Custom mode (user prompt)

```json
{
  "output": "video_intelligence",
  "mode": "custom",
  "prompt": "Extract the license plate number on the car.",
  "destination": { "url": "s3://us-west.s3.qencode.com/yourbucket/vi" }
}
```

`prompt` is **required** for custom mode. Result: `{"result": "…"}`.

## Search mode

At least one of `prompt` (text) or `media_prompt` (image URL) is required.

```json
{
  "output": "video_intelligence",
  "mode": "search",
  "prompt": "Man talking",
  "search_rank_threshold": 3,
  "search_options": ["visual", "audio", "transcription"],
  "destination": { "url": "s3://us-west.s3.qencode.com/yourbucket/vi" }
}
```

`search_options`: `visual`, `audio` (non-speech), `transcription` (speech only).  
`media_prompt` — JPEG/PNG URL, 128×128 min, ≤ 5 MB (image-based search).

Result example: `{"result": [{"start": 3, "end": 9, "rank": 1}, …]}`.

## Saving outputs

`destination.url` is a **folder** prefix (no trailing `/` — a trailing slash is rejected at submit). Optional `result_name` overrides the default filename (`description.json`, `categorization.json`, `moderation.json`, `custom.json`, `search.json`).

## Awaiting completion — do NOT hand-roll a polling loop

AI analysis takes longer than a plain transcode. Await it correctly:

1. **Call `wait_for_job` once** — it is bounded (`timeout_seconds`, default 600s,
   plus a hard `MAX_POLLS` ceiling). For Video Intelligence pass a generous
   deadline, e.g. `timeout_seconds: 600`. **Do NOT** hand-roll a repeated
   `get_job_status` loop ("check again … check again"): `get_job_status` is a
   one-shot snapshot with no stop condition, so an agent-driven loop polls
   effectively forever. Use `get_job_status`/`get_job_status_detailed` only for
   a single on-demand snapshot the user explicitly asks for.
2. **If it returns without a terminal status** (i.e. `status` is not `completed`
   / `error` — it hit the deadline or `MAX_POLLS`): report the **last observed
   `status` and `percent` verbatim**, hand the user the `task_token` +
   `status_url` to check later, and do **not** silently resubmit a new job.
3. **Never invent a root cause.** State the cause ONLY from the returned `error`
   / `error_description` (or the parsed result file). Do **not** guess a reason
   the API did not report — e.g. do not blame the duration minimum after you
   already verified the clip is long enough (29.95 s comfortably clears the 10 s
   floor). Cite duration limits only when checking duration *before* submit, or
   when the API actually returns `Unable to process video file`.

## Reading the result

After `wait_for_job` (or `get_job_status_detailed`), inspect `texts[]` in the status:

- `texts[].url` / `download_url` — folder base URL
- `texts[].storage.names.json` — the actual JSON filename (e.g. `categorization.json`)
- **Download and parse that file** — it holds the structured verdict.

> **CRITICAL — the result is in the file, NOT in the status payload.** The
> status `texts[].meta` block exposes fields like `meta.categories`,
> `meta.description`, `meta.result`, but for most modes they come back **`null`
> even on a fully successful job**. The real answer lives only in the downloaded
> JSON file. **Never report the result as "null" / "empty" based on
> `texts[].meta`** — that is the single most common misread of this output.
> Always fetch `url + "/" + storage.names.json` and parse it.
>
> Example: a completed `categorization` job shows `meta.categories: null` in
> status, while `categorization.json` contains
> `{"categories": [{"name": "Animation", "rating": 0.9}, …]}`. The file is the
> canonical answer.

## Schema pointers

Fields (may not all appear in committed `schema-digest` until upstream regen):
- `output`: `video_intelligence`
- `mode`, `categories`, `violation_reasons`, `prompt`, `media_prompt`
- `search_rank_threshold`, `search_options`, `result_name`

See also: `qencode://docs/storage` and official tutorial at docs.qencode.com.

## Gotchas

- **`encoder_version: 2` is required** — omitting it can fail with `Bad output format 'video_intelligence'`. `transcode_video` injects v2; `start_encode2_raw` must set it in the query.
- **https source only** — plan uploads accordingly (host file at a public HTTPS URL first).
- **`mode` is required** — not `features`. See `qencode://docs/gotchas` §13.
- **Duration minimums** — `description` / `categorization` / `moderation` / `custom` need **≥ 10 s**; `search` needs **≥ 4 s**. Shorter clips fail with `Unable to process video file`. Check duration first (metadata job or user input).
- Moderation/custom modes may incur higher AI cost than description.
