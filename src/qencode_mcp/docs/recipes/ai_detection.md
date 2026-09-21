---
recipe: ai_detection
title: AI-generated content detection
when_to_use: User needs trust & safety / provenance check — estimate whether a video is AI-generated with a verdict and per-frame confidence.
output_count: 1
needs_destination: optional (full JSON file path; default name ai_detection.json)
based_on: content/tutorials/transcoding/ai-detection.md
---

# Recipe — AI Detection

Analyzes sampled frames and returns a JSON verdict: **AI-GENERATED** or **REAL**, with per-frame reasoning and aggregate ratios.

## Minimal request

```json
{
  "query": {
    "source": "https://example.com/input.mp4",
    "encoder_version": 2,
    "format": [
      {
        "output": "ai_detection"
      }
    ]
  }
}
```

No extra parameters required. Without `destination`, the JSON lands in 24-hour temp storage.

## Save to your bucket

```json
{
  "query": {
    "source": "https://example.com/input.mp4",
    "encoder_version": 2,
    "format": [
      {
        "output": "ai_detection",
        "destination": {
          "url": "s3://us-west.s3.qencode.com/yourbucket/reports/ai_detection.json"
        }
      }
    ]
  }
}
```

`destination.url` must include **filename and extension** (full file path, not a folder).

## Output JSON shape

```json
{
  "total_frames": 5,
  "ai_frames": 3,
  "video_ai_ratio": 60.0,
  "verdict": "AI-GENERATED",
  "total_input_tokens": 6800,
  "total_output_tokens": 475,
  "errors": 0,
  "frames": [
    {
      "frame": "frame_0001.jpg",
      "input_tokens": 1373,
      "output_tokens": 95,
      "is_ai": true,
      "reasoning": "The image displays…",
      "video_ai_ratio": 60.0
    }
  ]
}
```

| Field | Meaning |
|---|---|
| `verdict` | `"AI-GENERATED"` or `"REAL"` |
| `video_ai_ratio` | Percentage of frames classified as AI (0–100) |
| `frames[].is_ai` | Per-frame classification |
| `frames[].reasoning` | Model explanation text |

## Reading the result

After the job completes (`list_jobs` / `get_job_status_detailed`):

1. Check `texts[]` in status for download URL / storage metadata.
2. Read the JSON file with `fetch_job_result` (pass `texts[].url` — a full
   `.json` file URL, or folder base + `storage.names.json`) and use its
   `result_json`. Give the user BOTH the file URL and a summary of the
   verdict. Use `fetch_job_result`, not a generic web fetch: the file
   sits in Qencode storage that blocks some built-in fetchers, and this tool
   reads it server-side. For an `s3://` URL, call `get_download_url` first.
3. **Check `errors` first — it tells you whether the analysis actually ran.**
   If the file's top-level `errors > 0`, or any `frames[].is_ai` is `null` (its
   `reasoning` starts with `ERROR:`), the analysis did **not** complete for this
   video. In that case `verdict` falls back to `"REAL"` with
   `total_input_tokens: 0` — but that is **not a real classification**.
   - Do **not** tell the user the video is "REAL" / not AI-generated.
   - Instead, tell them the AI-generated check **couldn't be completed for this
     video** and suggest retrying (or trying a different / longer clip).
   - Do **not** quote the raw `reasoning` error text — just report that the
     analysis failed.
4. Only when `errors == 0` and frames carry real `is_ai` values, summarize the
   actual result: verdict, ratio, and notable frame-level reasoning.

## Schema pointers

- `start_encode2.query.format[].output` — `ai_detection`
- `destination.url` — full path to `.json` file

See also: `qencode://docs/storage`, `qencode://recipe/vr_mode` (optional `vr_mode: 1` flattens VR frames before detection).

## Gotchas

- **`encoder_version: 2` is required** — omitting it can surface as `Bad output format 'ai_detection'`. `transcode_video` injects v2; `start_encode2_raw` must set it explicitly.
- For VR180/360 stereoscopic sources, set `vr_mode: 1` on the `ai_detection` format so frames are flattened before analysis — see `qencode://recipe/vr_mode`.
- Verdict is probabilistic — use as a signal, not legal proof.
- **A `"REAL"` verdict together with `errors > 0` (and `total_input_tokens: 0`)
  means the analysis failed — report it as an inconclusive / failed check, NOT
  as a REAL verdict.** See "Reading the result" step 3.
- Short clips may have few sampled frames (`total_frames` small).
- Always warn when using temp storage (no destination).
