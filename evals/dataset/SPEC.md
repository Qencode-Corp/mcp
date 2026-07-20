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

Cases span `tool_selection`, `argument_extraction`, `disambiguation`, `multi_step`, `negative`, `clarification`, `refusal`, `prompt_injection`, `adversarial`, `error_recovery` — covering both the transcoding tools and the Media Storage tools (`list_buckets`, `create_bucket`, `list_objects`, `get_download_url`, `download_url_to_bucket`; ids `st_*`).
