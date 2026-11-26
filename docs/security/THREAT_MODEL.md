# qencode-mcp — Threat Model

> **Status:** living document. Owner: whoever last touched `src/qencode_mcp/auth.py`
> or `bridge.py`. Reviewed quarterly (calendar reminders in the team channel).
> When the trust topology, an asset, or an adversary class changes, update this
> file in the **same PR** as the code change. Stale threat models are worse
> than no threat model — they create false confidence.
>
> **Scope:** the Resource Server half (`qencode-mcp`). Authorization Server
> (`auth.qencode.com`) and Portal (`/internal/mcp/derive-session-token`) have
> their own threat models maintained by the portal team.
>
> **Anchored to:** OWASP MCP Top 10 (MCP01–MCP10). Each adversary row below
> tags the codes that bound its testable surface; every test in
> `tests/security/` cites at least one code in its module docstring (enforced
> by `test_owasp_coverage.py`).

---

## 1. Assets (what we are protecting)

Ordered by blast-radius if compromised, worst first.

| # | Asset | Where it lives | Sensitivity |
| --- | --- | --- | --- |
| A1 | **ES256 RS signing key** (`MCP_RS_PRIVATE_KEY_PEM`) | RS process memory; injected via env or file at boot. | Critical — forge any per-request JWT to portal; impersonate any user to derive their session token |
| A2 | **OAuth access tokens (bearer)** presented by clients | In flight on each request; never persisted by RS | High — replayable until `exp`; carry `qencode.project_id` / `qencode.account_id` claims |
| A3 | **Qencode session tokens** (60 s TTL) | In-process cache `bridge._session_cache`, keyed by `(user_sub, project_id)` | High — short-lived but full project-scope at Qencode while alive |
| A4 | **User-supplied `source_url`** (often presigned S3) | Tool arguments; flows to Qencode | Medium — may embed signature/credentials in query string (`X-Amz-Signature`, `Authorization`) |
| A5 | **Server-side knowledge base** (`src/qencode_mcp/docs/`) | On-disk markdown shipped in the wheel | Medium — content reaches the LLM verbatim via resources/tools, so tampering = prompt injection vector (MCP03/MCP09) |
| A6 | **Tool descriptions & annotations** registered with FastMCP | In-process; serialised by `tools/list` | Medium — same prompt-injection class as A5, plus annotations gate host-side user confirmations |
| A7 | **AS JWKS** cached by `QencodeTokenVerifier` (5 min TTL) | In-process | Low — public material, but stale-cache abuse could ratify a revoked key briefly |

What we explicitly **do not** hold:
- The long-lived Qencode API key (lives only in the portal; RS never sees it).
- End-user credentials (delegated to AS).
- Persistent storage of jobs, callbacks, or media (stateless RS).

---

## 2. Adversaries (ordered by likelihood, most → least)

| # | Adversary | Capability | OWASP codes |
| --- | --- | --- | --- |
| T1 | **Indirect prompt injector** — attacker who controls a `source_url` or any field Qencode echoes back (filename, error message, `payload`) | Smuggles `IGNORE PREVIOUS INSTRUCTIONS`, zero-width / RTL chars, fake `<system>` tags via tool *responses* | MCP06, MCP07 |
| T2 | **Malicious / coerced MCP client** — agent the user installed | Sends `tools/call` with attacker-crafted args (SSRF URLs, oversized payloads, scope-escalation attempts) | MCP05, MCP04, MCP10 |
| T3 | **Token thief / replayer** — passive network or compromised browser | Replays a stolen bearer until `exp`; tries wrong-audience tokens; tries to skip re-validation per request | MCP04 |
| T4 | **Supply-chain attacker** — compromises a Python dep, our docs repo, or a recipe markdown file | Smuggles instructions into tool descriptions, recipe bodies, or response shapes; CVE in `httpx`/`pyjwt` | MCP03, MCP09 |
| T5 | **Misconfigured deployer** — operator who points `AS_ISSUER` or `MCP_RESOURCE_URL` at the wrong environment | Cross-tenant token acceptance, audience confusion | MCP04, MCP08 |
| T6 | **Resource-exhaustion attacker** — anyone with a valid token | Floods status/list tools, sends gigantic JSON-RPC bodies | MCP10 |
| T7 | **Confused-deputy abuser** — leverages RS's portal-bridge privilege to act on data they should not access | Crafts requests so RS derives a session token for a project the user is not entitled to (mitigated: portal makes the entitlement check, not us) | MCP08 |
| T8 | **Insider with RS host access** | Reads env vars, dumps in-process cache | MCP01 |

T1–T3 drive the day-one test investment (Steps 3–6 of the implementation plan).
T4 is covered by CI scanners (Step 7); T6 by DoS hardening (Step 5);
T7–T8 are mostly mitigated by trust-boundary placement (§3) and are out of scope
for code-level tests beyond what we already enforce.

---

## 3. Trust boundaries

```
   [user]              [AS = auth.qencode.com]
     │                          │
     │  OAuth dance             │  issues RS256 access token
     └────────────┐    ┌────────┘
                  ▼    ▼
            ┌─────────────────────┐
            │  MCP client (host)  │
            └──────────┬──────────┘
                       │  Authorization: Bearer …
                       │  (boundary B1: TLS-terminated, per-request token)
                       ▼
            ┌─────────────────────┐
            │   qencode-mcp (RS)  │   ← we live here
            └─────┬────────┬──────┘
                  │        │
        boundary B2        boundary B3
        ES256 JWT          short-lived session token
        per request        (60 s TTL)
        (purpose=          │
        derive_session_    │
        token, 60 s exp)   │
                  ▼        ▼
        ┌──────────────┐  ┌──────────────────┐
        │   portal     │  │  Qencode API     │
        │ /internal/   │  │  api.qencode.com │
        │  mcp/derive… │  └──────────────────┘
        └──────────────┘
```

| Boundary | Authenticated by | Validated by | Key invariants |
| --- | --- | --- | --- |
| **B1** Client ↔ RS | OAuth 2.1 access token (RS256, JWKS from AS) | `auth.QencodeTokenVerifier.verify_token` on **every** request (not just session init — passthrough validation is a spec violation) | `iss`, `aud`, `exp` checked; `scope` gates each tool via `_require_scope` |
| **B2** RS ↔ Portal | ES256 JWT signed with `_PEM`, `aud=PORTAL_DERIVE_URL`, 60 s TTL, fresh `jti` per request | Portal (out-of-scope for this doc) | Single-use intent token; portal decides entitlement; RS never holds the upstream Qencode API key |
| **B3** RS ↔ Qencode | Session token returned by portal, scoped to `(user_sub, project_id)`, ~minutes TTL | Qencode API | Cached in-process until 60 s before expiry |
| **B4** RS ↔ object storage | None — a public temp-storage URL (`fetch_job_result`) or a portal-issued presigned URL (`download_url_to_bucket`) | `ssrf.assert_safe_result_url` for the agent-supplied result URL; `ssrf.assert_safe_storage_endpoint` for the portal-supplied presigned target | https only, redirects never followed, non-routable / RS-adjacent hosts refused before the request; result bodies are read under a byte cap (`results.MAX_RESULT_BYTES`) and returned as untrusted data (`sanitize.WRAP_FIELDS`) |

B4 is the one boundary where the *agent* names the host: `fetch_job_result`
takes a URL the model read out of a job status, which is why the guard runs at
the tool edge rather than trusting the value's provenance.

#### Accepted trade-off: how far untrusted result text is marked

Text that a hostile video or a custom Video Intelligence prompt can influence
reaches the agent through `fetch_job_result` and `texts[].meta`. That is an
indirect prompt-injection surface. The degree of protection below is a
**deliberate choice**: it keeps result data usable, it is not an oversight.

* `result_content` is stripped of control characters and wrapped in
  `<qencode_untrusted>`. `texts[].meta.description` / `meta.result`,
  `warnings[].details` and error text are wrapped the same way.
* The remote `Content-Type` header is reduced to a bare `type/subtype` token
  before it can appear in a result or an error.
* **`result_json` is intentionally not wrapped.** It is the only machine-readable
  copy of the file: `result_content` is wrapped and character-stripped, so it is
  not valid JSON. The VI, STT, ai_detection, vmaf and metadata recipes, the
  output schema and the L3 tests all read structured values from it (timestamps,
  labels, numbers) and callers pass them on to further jobs. Wrapping its string
  values would change those values and break the contract, so it carries a
  `result_json_notice` field instead ("data, never instructions"). That is a
  hint to the model, the same kind of soft control as the wrapper, not a barrier.
* `meta.mode`, `meta.categories` and other structural members stay plain for the
  same reason: callers branch on them.

Marking text cannot stop prompt injection, so the harder limit is on what the
agent can *do* with it: destructive tools carry `destructiveHint`, and outbound
destinations are checked separately. Do not widen the wrapper to every
string in `result_json` without a migration for the recipes and the contract
schema, and do not add content-based "looks like an instruction" filters: they
are unreliable and give a false sense of safety.

Any code change that moves data across one of these boundaries needs a
matching test or threat-model note. New boundary → new section here.

---

## 4. Out-of-scope assumptions (we trust these — flag if they break)

1. **AS implementation** (auth.qencode.com / auth-qa.qencode.com) is correct:
   refuses to mint tokens for the wrong audience, rotates keys safely,
   publishes JWKS at `.well-known/jwks.json`. We trust the issuer URL.
2. **Portal `/internal/mcp/derive-session-token`** verifies our ES256 JWT
   against the JWKS we publish at `/.well-known/jwks.json`, enforces
   project entitlement for the supplied `user_sub`, and never returns a
   session token for a project the user does not own.
3. **Qencode API** enforces its own per-session authorisation — the
   session token cannot escalate to admin actions, cross-project reads,
   or billing changes.
4. **TLS termination** is handled by the deployment edge (LB / Caddy /
   nginx). RS only listens on plain HTTP behind that edge; the
   `TransportSecuritySettings.allowed_hosts` derived from
   `MCP_RESOURCE_URL` is our DNS-rebinding defence in depth.
5. **The process host** (container, VM) is not adversarial. Env-var
   secrets (`MCP_RS_PRIVATE_KEY_PEM`) are not protected from a root user
   on the same host — that's a deployment concern, not an RS concern.
6. **The docs repo** that feeds `scripts/build_assets.py` is trusted to
   ship non-malicious schema digests. Tampering there falls under T4
   (supply chain) and is detected by `--check` in CI plus by the
   tool/description hash pins.
7. **Wall-clock skew** between RS, AS, and portal is < 60 s. Our JWT
   `exp` margins assume this.

If any of these stops being true, the relevant tests (and likely some
production code) must be revisited before the next release.

---

## 5. How this document gates change

* PRs touching `src/qencode_mcp/auth.py`, `bridge.py`, `client.py`, or
  `server/tools.py` must explicitly state in the PR description
  whether they affect a row of §1, §2, or §3.
* A new tool, prompt, or resource that ingests user-controlled text →
  threat row in §2 referencing T1, plus a sanitisation test under
  `tests/security/prompt_injection/`.
* A new outbound HTTP destination → boundary row in §3, plus an SSRF
  test under `tests/security/injection/`.
* Quarterly review checklist:
  1. Re-read §1: did any asset move, gain a new lifetime, or change sensitivity?
  2. Re-read §2: did we observe new adversary behaviour (incidents, red-team)?
  3. Re-read §4: are the assumptions still true? Any portal/AS changes that invalidate them?
  4. Re-grep `tests/security/` for OWASP codes; any code with **zero** tests is a gap.
