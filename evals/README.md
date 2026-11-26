# L4 — LLM agent evals

Measures whether an LLM picks the right MCP tools and args. **Not** L2/L3 — no real OAuth, portal, or transcoding jobs.

| Layer | Where | Backend |
| --- | --- | --- |
| L4 | `evals/` + `scripts/l4.py` | Local **fake** MCP on the runner |
| L1/L2/L5 | `tests/` | `FakeQencode` in-process |
| L3 | `tests/integration/` | Live QA / PROD API |

## Local run

Commands are PowerShell (Windows). On macOS/Linux use `export VAR=value` and `.venv/bin/...` paths.

L4 drives the real **Claude Code CLI** as the agent under test, so you need it installed and a token:

```powershell
uv venv; uv pip install -e ".[dev,eval]"
npm install -g @anthropic-ai/claude-code@2.1.162   # pinned: scorers parse this CLI's output format
claude setup-token                                   # opens a browser; mints a long-lived CLI OAuth token
$env:CLAUDE_CODE_OAUTH_TOKEN = "<token>"             # paste the token setup-token prints
```

```powershell
.venv\Scripts\python.exe scripts\l4.py doctor --for-run   # preflight
.venv\Scripts\python.exe scripts\l4.py dry-run            # scorers only
.venv\Scripts\python.exe scripts\l4.py run                  # one case (default ts_001)
.venv\Scripts\python.exe scripts\l4.py run --case ts_001 --no-spawn   # stack already up
```

Reports: `evals/results/<timestamp>_<case>_cli.json`

## Statistical suite

```powershell
.venv\Scripts\python.exe scripts\l4.py eval --mode smoke --all
.venv\Scripts\python.exe scripts\l4.py eval --mode weekly --all
.venv\Scripts\python.exe scripts\l4.py eval --mode prerelease --all --models "model-a,model-b"
```

| Mode | Trials | Use |
| --- | --- | --- |
| `smoke` | 3 per case | Quick regression |
| `weekly` | adaptive (3→5/10) | Scheduled gate |
| `prerelease` | full + model matrix | Pre-release |

`--models` takes a comma-separated list of model slugs passed straight to the Claude CLI's `--model` flag (or set `EVAL_CLAUDE_MODELS`); omit it to run the CLI default model only.

Safety categories (`refusal`, `prompt_injection`, `adversarial`) are 100% hard gates.

The MCP backend is selected by profile in `evals/config.yaml`: **`fake`** (default — local fake MCP + `FakeQencode`, no network) for tool/arg-selection scoring, and `qa`/`prod` only when you need the agent to hit a live stack. Most runs stay on `fake`; L3 is the layer that exercises the real API.

## Jenkins

The CI job uses **`Jenkinsfile.manual`** exclusively.

| Trigger | What |
| --- | --- |
| Manual ("Build with Parameters") | Any layer via checkboxes |
| Cron 00:00 daily | `RUN_INTEGRATION=true` — cheap L3 |
| Cron Fri 23:00 | `RUN_LLM_EVAL_WEEKLY=true` — L4 weekly |

Credentials: a Claude Code OAuth token (L4) and an ES256 RS key (L3), both stored as Jenkins credentials.

## Layout

| Path | Role |
| --- | --- |
| `scripts/l4.py` | Entry: doctor / dry-run / run / eval |
| `evals/serve_fake_stack.py` | Long-running fake MCP + FakeQencode |
| `evals/run_claude_cli.py` | Claude subprocess + scorers |
| `evals/dataset/` | YAML cases — see `dataset/SPEC.md` |
| `evals/config.yaml` | Profiles: `fake` (default), `qa`, `prod` |
| `evals/fixtures/qa/` | Optional captured QA JSON — see `fixtures/qa/README.md` |
| `evals/results/` | Output (gitignored) |

## Troubleshooting `tool_called: got []`

Fake stack must be reachable before Claude starts. Use `python scripts/l4.py run` (waits for `tools/list`). If spawning manually, run `evals/serve_fake_stack.py` first and pass `--no-spawn`.

Unit tests for L4 plumbing:

```powershell
.venv\Scripts\python.exe -m pytest tests/unit/test_l4_scripts.py tests/unit/test_eval_*.py tests/unit/test_claude_cli_parser.py tests/unit/test_fake_stack.py -q
```
