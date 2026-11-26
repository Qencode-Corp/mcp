# L3 — integration against live Qencode

Exercises the real auth → portal derive → Qencode API chain via in-process tool handlers (`DirectCallContext`). Does **not** retest MCP HTTP + live OAuth (see `ASSUMPTIONS.md`).

**Disabled by default** — every L3 test skips unless `L3_INTEGRATION=1` is set. The `scripts/integration.py` launcher sets it for you; only raw pytest runs need it manually.

Profiles: **QA** (`env.qa`) or **PROD** (`env.prod`). PROD is the primary profile — Jenkins nightly runs against it. Every target below works with either profile: swap `qa` for `prod`. (Note: the Media Storage tests pass on QA but fail on prod until `derive-storage-access` ships there — see below.)

## Files

| Path | In git? | Purpose |
| --- | --- | --- |
| `tests/integration/env.qa` | yes | QA endpoints + PEM path (no tenant ids) |
| `tests/integration/env.prod` | yes | PROD endpoints (no tenant ids) |
| `tests/integration/env.{qa,prod}.local` | no | Per-machine overrides, **tenant ids** (`L3_USER_SUB`, `L3_PROJECT_ID`, `L3_ACCOUNT_ID`) go here or in Jenkins credentials (QCD-5452); loaded after base |
| `envconf/*.pem` | no | ES256 signing key — never commit |
| `tests/integration/_seed/resources.json` | yes | Public seed-video URLs for job-creating tests |

## One-time setup

```bash
mkdir -p envconf
cp /path/to/your/test_rs_key.pem envconf/mcp_rs_key.pem
chmod 600 envconf/mcp_rs_key.pem
```

`env.qa` / `env.prod` point at `envconf/mcp_rs_key.pem`; the key must be one the target portal trusts.

> **Security note.** Never copy `envconf/*.pem` onto shared hosts. `L3_PROFILE` (`prod` by default, or `qa`) picks the target.

To verify tenant ids, decode a portal session JWT:

```bash
python scripts/check_auth_qa_claims.py --print-claims --token "eyJ..."
```

## Running

```bash
python scripts/integration.py qa doctor    # env / PEM / JWKS / seed — no tests
python scripts/integration.py qa smoke       # 2 public checks (no portal)
python scripts/integration.py qa bridge      # 3 portal-derive checks (no jobs)
python scripts/integration.py qa cheap       # no job creation
python scripts/integration.py qa contract    # schema drift (1 job)
python scripts/integration.py qa capture     # dump fixtures → evals/fixtures/qa
python scripts/integration.py qa jobs        # all job-creating tests
python scripts/integration.py qa storage     # Media Storage bucket tools (QA only)
python scripts/integration.py qa all         # full suite (smoke gate + rest)
```

### Media Storage

The 5 bucket tools (`list_buckets`, `create_bucket`, `list_objects`,
`get_download_url`, `download_url_to_bucket`) are tested in
`test_storage_real.py`. All 4 tests are marked `l3` + `l3_full_only`.

The `l3_full_only` marker is what keeps them out of the **Jenkins nightly**:
that cron runs the cheap marker (`l3 and not l3_prod and not l3_full_only`),
so storage runs on Jenkins only with `INTEGRATION_CREATE_JOBS=on` (full). The
portal `derive-storage-access` endpoint is **QA-only** for now, so on the prod
profile these **fail** (clean `404`/not-found from the bridge) until storage
ships to prod — excluding them from the nightly cheap run keeps the prod `main`
nightly green in the meantime. No skip-gate / extra env var; once storage is on
prod they just start passing.

Locally they pass against QA — run `scripts/integration.py qa storage` (by
file path) or `qa all`; the `qa cheap` target also picks them up (it only
filters out `l3_creates_jobs`, which storage isn't).

Storage writes create a bucket + one object but no transcoding jobs, so they
don't touch `L3_JOB_BUDGET`. The bucket name is deterministic
(`<prefix>-mcp-l3-<project8>`) so re-runs are idempotent (create → `exists`,
upload overwrites the same key).

Against PROD (same targets, `prod` profile):

```bash
python scripts/integration.py prod doctor       # preflight against prod
python scripts/integration.py prod prod-smoke    # PROD JWKS only (no portal, no jobs)
python scripts/integration.py prod all           # full suite against the prod test account
```

Pass extra pytest args after `--`:

```bash
python scripts/integration.py qa cheap -- -k redaction
```

Raw pytest (without wrapper):

```bash
set -a; . tests/integration/env.qa; set +a
export L3_INTEGRATION=1
pytest -v tests/integration
```

## Jobs and cost

- Tests marked `l3_creates_jobs` submit real jobs. Payloads are tagged (`qa-<sha>-…` or `prodtest-…`).
- `L3_JOB_BUDGET` (default `10` in env files) caps jobs per run.
- E2E tests use **no destination** → Qencode 24h temp storage; outputs auto-expire.
- No cancel API — see `ASSUMPTIONS.md` and `scripts/l3_cleanup.py`.

## Pre-release flake check

```bash
python scripts/integration.py qa all --repeat 10
python scripts/flake_stats.py --local flake-runs/all
```

Target: under 1% fail rate across repeated runs.

## Adding tests

Use the `mcp_ctx` fixture and `await mcp_ctx.call_tool(...)`. It calls tool coroutines in-process with real `user_sub` / `project_id`, so the bridge → portal → API path is exercised.

`ASSUMPTIONS.md` documents the contract we rely on (portal claim layout, no-cancel-API, what L3 deliberately does **not** cover) — read it before adding tests or debugging a portal/API drift. Capture workflow for L4 fakes: `evals/fixtures/qa/README.md`.
