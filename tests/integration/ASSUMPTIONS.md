# L3 assumptions

If any of these change upstream, L3 fails in predictable ways. Update this file together with the detecting test.

## Topology

- **QA** or **PROD** profile via `env.qa` / `env.prod` — not a separate staging tenant.
- Portal `/internal/mcp/derive-session-token` accepts ES256 JWTs whose public key is on the RS `/.well-known/jwks.json`.
- `(L3_USER_SUB, L3_PROJECT_ID)` resolves to an account that can create jobs.

## Qencode API (locked by contract-drift tests)

- `POST /v1/create_task` → `{task_token, upload_url, …}` with `error: 0`.
- `POST /v1/start_encode2` expects `query` as a JSON string wrapping `{"query": {...}}` (`client.start_encode2` auto-wraps).
- `POST /v1/status` takes `task_tokens` (plural) → `{statuses: {<token>: …}}`.
- Terminal statuses: `{completed, error, failed}`.
- Completed jobs expose `videos[]` / `images[]` with fetchable `url` fields.

## Default 24h storage (mandatory e2e)

Jobs **without** `destination` land in Qencode temp storage (~24h TTL). Returned URLs are publicly HEAD-able. E2E tests in `test_e2e.py` depend on this — no external bucket required.

## Portal derive contract

- `user_sub` must be `user_<activation_code>` (portal `users.activation_code`).
- RS JWT: ES256, `iss=MCP_RESOURCE_URL`, `aud=portal derive URL`, `purpose=derive_session_token`, `mcp_user_sub` matches body `user_sub`.
- Portal caches JWKS ~5 min after key rotation.

## Cleanup

| Level | Mechanism |
| --- | --- |
| Per test | `conftest.py` clears bridge cache + tool client singleton |
| Per session | Config fields restored after L3; job ledger written to `l3-jobs-<run_id>.log` |
| Cross-run | `scripts/l3_cleanup.py` — `--report-only` in CI; `--list-portal` for operator sweep |

No cancel/delete API on Qencode v1 — jobs run to completion; default-storage outputs expire on their own.

## Out of scope

- Pagination of account-wide job history (the transcoding API has no list-jobs
  endpoint; `list_jobs` only hydrates `task_tokens` the caller already has).
- Webhook signature verification (callbacks go direct to user URL).
- Full 5xx matrix against live API (covered in L2 fakes).
- MCP HTTP with live OAuth token (L1 mocks AS; quarterly `check_auth_qa_claims.py` for claim drift).
- Mutation testing / per-file coverage gates (deferred).

## Contract drift

1. Check Qencode changelog.
2. Decide: connector change or upstream bug?
3. Update `contract/schemas/*.json` only after that decision — never auto-update.
