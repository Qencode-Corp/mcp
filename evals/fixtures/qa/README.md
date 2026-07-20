# QA fixture capture

Golden JSON from live QA for calibrating `FakeQencode`. **Generated** by capture scripts — do not hand-edit except to fix redaction.

## Capture

```bash
python scripts/integration.py qa doctor
python scripts/integration.py qa capture
```

Optional extras:

```bash
python scripts/capture_qa_fixtures.py --capture-tool-submit --capture-start-encode2-raw
python scripts/capture_qa_fixtures.py --capture-api-errors
```

## Layout (after capture)

```
evals/fixtures/qa/
  manifest.json
  portal/derive_session_token_ok.json
  api/                    # raw QencodeClient responses
    create_task.json
    start_encode2.json
    status_terminal.json
    ...
  mcp_tools/              # tool handler returns (post-sanitization)
    get_job_status.json
    transcode_video_submit.json
    ...
```

| Layer | Source | Used for |
| --- | --- | --- |
| `api/` | `QencodeClient` | `FakeQencode` HTTP simulator |
| `mcp_tools/` | Tool handlers | What the LLM sees after `sanitize_qencode_payload` |

## Use locally

```python
from tests.unit._fakes.qencode import FakeQencode

fake = FakeQencode.from_qa_fixtures(auto_complete_after_polls=2)
```

Pre-seed per case: `evals._support.fake_seed.apply_fake_setup(fake, case["fake_setup"])`.

## Git

`*.json` bodies are **gitignored** (session tokens, signed URLs). Only this README and `.gitkeep` dirs are committed. Re-capture after api-qa or tool output schema changes.

L3 uses `DirectCallContext` (in-process), not MCP HTTP wire capture — tool dicts match `structuredContent`.
