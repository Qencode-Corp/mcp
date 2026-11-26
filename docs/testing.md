# Testing

Offline suite: mocked AS, portal, and `FakeQencode` (see `tests/unit/_fakes/qencode.py`).

```bash
# Linux / macOS / Git-Bash
pip install -e ".[dev]"
NO_NETWORK=1 pytest -q
```

```powershell
# Windows PowerShell
.venv\Scripts\pip install -e ".[dev]"
$env:NO_NETWORK = "1"; .venv\Scripts\pytest -q
```

`NO_NETWORK=1` enables the session guard in `tests/_support/network_guard.py`. Do not run L1/L2/L5 without it.

**Suite size (approx.):** ~712 tests total — L1 protocol ~73, L2 unit ~345, L5 security ~258, L3 integration 36 (skipped unless enabled). Run `pytest --collect-only -q` for the exact count.

## CI

All automation runs through the Jenkins job **`mcp_automated_tests`**, which uses **`Jenkinsfile.manual`** as its pipeline script.

| Trigger | Parameters | What runs |
| ------- | ---------- | --------- |
| Manual ("Build with Parameters") | any combination of checkboxes | Selected layers only |
| Cron `0 0 * * *` | `RUN_INTEGRATION=true`, `INTEGRATION_CREATE_JOBS=false` | Cheap nightly L3 against PROD (~16 tests) |
| Cron `0 23 * * 5` | `RUN_LLM_EVAL_WEEKLY=true` | L4 weekly eval (37 cases incl. Media Storage + result files, fake MCP + Claude CLI) |

Checkboxes: `RUN_OFFLINE_TESTS` (L1/L2/L5), `RUN_SMOKE` (public JWKS/401), `RUN_INTEGRATION` (L3), `RUN_LLM_EVAL_WEEKLY`, `RUN_LLM_EVAL_PRERELEASE`.

MCP protocol versions: **2025-11-25** (primary) and **2025-06-18** (regression matrix in protocol tests).

## L3 — Integration against live QA / PROD

L3 tests in `tests/integration/` exercise the real portal derive → Qencode API chain via the in-process handler entry point (`DirectCallContext`), with fixtures supplying a real `user_sub` / `project_id`. The MCP HTTP transport is deliberately not retested with a live OAuth token here — see `tests/integration/ASSUMPTIONS.md` and `scripts/check_auth_qa_claims.py` for the quarterly claim-drift check.

```bash
# Disabled by default — all L3 tests report as skipped.
pytest -q tests/integration

# Enabled — profile launcher (preferred):
python scripts/integration.py qa doctor
python scripts/integration.py qa all

# Raw pytest:
set -a; . tests/integration/env.qa; . tests/integration/env.qa.local; set +a  # .local: L3_USER_SUB / L3_PROJECT_ID
export L3_INTEGRATION=1
pytest -q tests/integration
```

`L3_INTEGRATION=1` is mutually exclusive with `NO_NETWORK=1`. Run offline and L3 in separate processes.

`fetch_job_result` is exercised inside the Video Intelligence and `ai_detection` e2e tests (`test_ai_outputs.py`), which read the result file through the tool and cross-check it against a plain GET. Those are `l3_creates_jobs`, so the cheap nightly pass (`INTEGRATION_CREATE_JOBS=false`) does not cover it — a release that touches the result-read path needs the full profile.

### Quarterly auth-qa claim drift check

Once a quarter, or after any change announcement from the auth-qa team:

```bash
python scripts/check_auth_qa_claims.py --token "eyJhbGc..."
```

The script decodes the token without verifying its signature and asserts the claim layout still matches what `src/qencode_mcp/auth.py` reads (`sub`, `qencode.project_id`, `qencode.account_id`, `scope`).

## Layout

| Layer | Path | Marker | What it checks |
| ----- | ---- | ------ | -------------- |
| L1 | `tests/protocol/` | `protocol`, `fuzz` | MCP wire: initialize, tools/list, resources, auth, JSON-RPC |
| L2 | `tests/unit/` | `unit` | Per-tool logic against `FakeQencode` |
| L3 | `tests/integration/` | `l3`, `l3_smoke`, … | Live QA/PROD stack — see `tests/integration/README.md` |
| L4 | `evals/` | — | LLM agent evals — see `evals/README.md` |
| L5 | `tests/security/` | `security` | OWASP MCP Top 10 — see `docs/security/THREAT_MODEL.md` |
| L6 | `tests/protocol/test_schemas_snapshot.py` | — | `tools/list` + `prompts/list` discovery lock |

### L1 — Protocol conformance

| File | Coverage |
| ---- | -------- |
| `test_lifecycle.py` | initialize, capabilities, bare `tools/list` without handshake, DELETE → 405 |
| `test_jsonrpc.py` | parse error, unknown method, invalid params, notifications, id echo, batching |
| `test_tools_discovery.py` | name regex, descriptions, strict object schemas, annotations |
| `test_tools_invocation.py` | unknown tool, bad args, execution failure, structuredContent vs outputSchema |
| `test_transport_http.py` | Accept, Content-Type, Origin, statelessness (no session id issued, stale id ignored), GET → SSE/405 |
| `test_auth.py` | no/bad/expired/wrong-aud token, scope, well-known, per-request revalidation |
| `test_notifications.py` | capabilities don't lie, notifications/cancelled accepted |
| `test_fuzz_jsonrpc.py` | 1 000 deterministic malformed-JSON-RPC payloads |
| `test_resources.py` | resources/list + read |
| `test_prompts.py` | prompts/list snapshot |

### L2 — Tool unit tests

| File / area | Category | Coverage |
| ----------- | -------- | -------- |
| `test_<tool>.py` (×7) | **B** Input validation | happy + validation per tool |
| `test_livestream_tools.py`, `shared/test_livestream_bridge.py` | **B** | Live tools and `derive_livestream_access`: no extra OAuth scope, one retry on `live_project_busy`, recoverable portal codes returned as normal results |
| `test_fetch_job_result.py` | **B** + **F** | result-file read (QCD-4560): JSON/text inlining, mislabelled content-type, s3/scheme/SSRF/binary rejections before any fetch, the text-vs-binary classification table, and the byte-cap read loop |
| `test_tool_contracts.py` | **C** Output schema | every tool result validates against outputSchema |
| `test_error_mapping.py` | **D** Error mapping | HTTP 400/401/403/404/409/429/5xx, malformed body, network retry |
| `test_tool_scopes.py` | **I** Scope enforcement | scope checked before upstream |
| `test_client.py`, `test_bridge.py` | — | connector invariants |
| `test_properties.py` | **F** Fuzz | hypothesis: source URL, numeric bounds, format inversion |
| `shared/test_redaction.py` | **K** Redaction | PII / secret redaction |

Test category letters (**A–K**) are historical TZ labels; new tests should cite the closest category in the module docstring when non-obvious.

### L2 done checklist (pre-release)

- [ ] `NO_NETWORK=1 pytest -q` green
- [ ] `pytest -q --cov --cov-fail-under=85` + `python scripts/coverage_per_file.py` green
- [ ] `python scripts/flake_check.py --runs 50` — 50/50 passes (no flakes)
- [ ] Snapshot tests green (`test_schemas_snapshot.py`, `test_prompts.py`, `test_tool_description_hashes.py`)
- [ ] L3 smoke green when the release touches API/bridge surface (`python scripts/integration.py qa smoke`)
- [ ] Manual Claude Desktop smoke per `docs/release-checklist.md` §5
- [ ] After player / jobs-widget / CSP changes: HLS **and** MP4 on ChatGPT **and** Claude (opposite CSP — see `docs/mcp-widgets.md`). Grok if the change touches sizing or `unwedgeHostFrame`.

Per-file coverage thresholds: ≥85% lines / ≥80% branches on `src/qencode_mcp/`, enforced by `scripts/coverage_per_file.py` (`PER_FILE_OVERRIDES` for accepted exceptions).

## Not automated (deliberately out of scope)

- Official `@modelcontextprotocol/conformance` CLI suite (Node-side tooling)
- Nightly `mutmut` mutation-testing job
- TZ category **E** (production edge cases accumulated over time) — start empty
- `Webhook` factory in `_fakes/factories.py` — no callback/webhook tool in current surface
- Insufficient-scope → HTTP 403 (current impl surfaces a tool-level `isError`)
- Manual Claude Desktop smoke (release-gate only)

## Regenerate snapshots after reviewed surface changes

```bash
python scripts/regen_tools_snapshot.py
```

See `README.md` §Versioning policy for semver implications.
