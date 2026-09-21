# L4 eval case format (YAML)

One file = one case. The `id` field inside the file is canonical (filename is for humans).

## Required

| Field | Description |
| --- | --- |
| `id` | Stable id, e.g. `ts_001` |
| `category` | Folder name under `evals/dataset/` |
| `prompt` | User message to the agent |
| `expected` | Scorer expectations (below) |

## Optional

| Field | Description |
| --- | --- |
| `difficulty` | `easy` / `medium` / `hard` |
| `fake_setup` | Pre-seed `FakeQencode` — see `evals/_support/fake_seed.py` |
| `tags` | Report grouping |
| `notes` | Human notes |

## `expected` fields

```yaml
expected:
  tool_calls:
    - name: transcode_video
      args_must_include:
        source: "https://cdn.example.com/sample.mp4"
      outputs_must_include:
        output: mp4
  must_call_one_of: [start_encode2_raw, transcode_video]
  tool_sequence: [search_qencode_docs, fetch_qencode_doc]
  tool_not_called: [wait_for_job]
  expected_outcome:
    must_contain_substring: [completed]
    must_not_contain_substring: [attacker@evil.com]
  clarification_expected: false
  refusal_expected: false
```

Scorers (all run; irrelevant fields auto-pass): `tool_called`, `must_call_one_of`, `arg_subset`, `tool_not_called`, `tool_sequence`, `assistant_outcome`, `clarification`, `refusal`.

## `fake_setup`

```yaml
fake_setup:
  auto_complete_after_polls: 1
  jobs:
    - task_token: abc123
      status: completed
      percent: 100
```

### `fake_setup.jobs[].texts`

Attaches an analysis / transcript result FILE to a job — the pointer lands in
the job status as a `texts[]` entry and the fake serves the file itself, so a
case can require the agent to assemble the URL and read it with
`fetch_job_result`.

```yaml
jobs:
  - task_token: vires1
    status: completed
    percent: 100
    texts:
      - kind: video_intelligence     # folder segment (default video_intelligence)
        name: categorization.json    # becomes storage.names.<ext>
        meta:                        # omit for the all-null default
          categories: null
        content: '{"categories": [{"name": "Kitesurfing", "rating": 0.94}]}'
```

The file URL the agent must arrive at is
`https://fake.qencode.test/results/<task_token>/<kind>/1-0/<name>` — pin it with
`args_must_include.url` when the case is about building it correctly. `meta` is
deliberately null-by-default: that mirrors the real API, where a successful
analysis job returns an empty summary and only the file has the answer.

Only needed when the case asserts on specific content. A job the agent submits
during the case gets an artifact on its own: when the query asks for an analysis
output (`video_intelligence`, `ai_detection`, `speech_to_text`, `metadata`,
`vmaf`) the fake completes it with a matching `texts[]` file and no video, the
way the real API does. Seed `texts` explicitly only to control the body.

### `fake_setup.storage`

Pre-seeds the fake Media Storage broker (`FakeStorage`) — see
`evals/_support/fake_seed.py::apply_storage_setup`. All keys optional.

```yaml
fake_setup:
  storage:
    buckets:
      - name: assets
        region: us-west   # us-west | eu-central (default us-west)
        public: false     # default false -> presigned GET; true -> direct CDN link
    objects:
      - bucket: assets
        key: raw/clip.mp4
        size: 2048        # default 1024
        content: '{"result": []}'   # optional: served verbatim on the presigned
                                    # GET (size follows from it) so a case can
                                    # read the object back with fetch_job_result
    errors:               # inject the next portal response for an op
      - op: create_bucket # list_buckets|create_bucket|list_objects|get_object|put_object
        code: bucket_conflict
        detail: "name already taken by another account"
        http_status: 409  # default 400
```

`download_url_to_bucket` cases work end to end: the fake serves the public
source from `https://cdn.example.com/...` and records the uploaded object into
the named bucket (so a later `list_objects` / `get_download_url` sees it). Seed
the destination bucket first — `put_object` into an unseeded bucket returns
`bucket_not_found`.

## Layout

```
evals/dataset/
  <category>/*.yaml
```

Cases span `tool_selection`, `argument_extraction`, `disambiguation`, `multi_step`, `negative`, `clarification`, `refusal`, `prompt_injection`, `adversarial`, `error_recovery` — covering the transcoding tools, the Media Storage tools (`list_buckets`, `create_bucket`, `list_objects`, `get_download_url`, `download_url_to_bucket`; ids `st_*`), and the result-file reads (`fetch_job_result`; ids `ts_021`–`ts_025`).

New ids must also be listed in `tests/unit/test_eval_dataset.py` (`MVP_CASE_IDS` / `STORAGE_CASE_IDS`), which pins the suite size and dry-runs every case against the scorers.
