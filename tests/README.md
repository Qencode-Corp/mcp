# Test suite

| Layer | Path | Marker | What it checks |
| --- | --- | --- | --- |
| L1 | `tests/protocol/` | `protocol`, `fuzz` | MCP wire: initialize, tools/list, resources, auth, JSON-RPC |
| L2 | `tests/unit/` | `unit` | Per-tool logic against `FakeQencode` (no network), including Media Storage and live streaming (`test_livestream_tools.py`, `shared/test_livestream_bridge.py`) |
| L3 | `tests/integration/` | `l3`, `l3_smoke`, `l3_creates_jobs`, … | Live QA or PROD stack — manual / Jenkins only |
| L4 | `evals/` | — | LLM agent evals (fake MCP) — see `evals/README.md` |
| L5 | `tests/security/` | `security` | OWASP MCP Top 10 — see `docs/security/THREAT_MODEL.md` |
| L6 | `tests/protocol/test_schemas_snapshot.py` | — | `tools/list` + `prompts/list` discovery lock |

## Run offline (L1 + L2 + L5)

```bash
NO_NETWORK=1 pytest -q
```

`NO_NETWORK=1` enables the session guard in `tests/_support/network_guard.py`. Do not run L1/L2/L5 without it. Run `pytest --collect-only -q` for the exact count.

L3 needs `L3_INTEGRATION=1` and real env — see `tests/integration/README.md`. Never combine `L3_INTEGRATION=1` with `NO_NETWORK=1`.

## CI

Jenkins job **`mcp_automated_tests`** → **`Jenkinsfile.manual`** (only pipeline in this repo).

| Trigger | What |
| --- | --- |
| Manual | Any combination: offline L1/L2/L5, smoke, L3, L4 weekly/prerelease |
| Cron 00:00 daily | Cheap L3 against PROD |
| Cron Fri 23:00 | L4 weekly eval |

Offline L1/L2/L5 also run locally via `NO_NETWORK=1 pytest -q`.

## Coverage and flakes (local)

```bash
pytest -q --cov --cov-fail-under=85
python scripts/coverage_per_file.py
python scripts/flake_check.py --runs 10
```

Per-file overrides live in `scripts/coverage_per_file.py::PER_FILE_OVERRIDES`.

## Snapshots (intentional tool-surface changes only)

| File | Pins |
| --- | --- |
| `tests/protocol/tools_list.snapshot.json` | Full `tools/list` shape |
| `tests/protocol/prompts_list.snapshot.json` | Full `prompts/list` shape |
| `tests/protocol/tool_description_hashes.json` | SHA-256 per tool description |

Update snapshots in the same PR as the change. See `README.md` §Versioning policy.

## Layout

```
tests/
  _support/       # shared helpers (MCP client, fakes, auth)
  protocol/       # L1
  unit/           # L2 (+ _fakes/, _fixtures/, shared/)
  integration/    # L3
  security/       # L5
```

More detail: `docs/testing.md` (canonical test plan).
