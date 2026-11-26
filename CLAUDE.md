# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

`qencode-mcp` is the Resource Server (RS) half of the Qencode MCP integration. It exposes the [Qencode Transcoding API](https://docs.qencode.com/api-reference/transcoding) as MCP tools, resources, and prompts over **streamable HTTP**, secured by OAuth 2.1 (the AS lives elsewhere, on `auth.qencode.com` / `auth-qa.qencode.com`). There is no stdio / static-`QENCODE_API_KEY` mode — the server only runs OAuth-protected over HTTP.

The connector is deployed in both environments: production `https://mcp.qencode.com/mcp` (Authorization Server `https://auth.qencode.com`) and QA `https://mcp-qa.qencode.com/mcp` (`https://auth-qa.qencode.com`). See `docs/oauth-spec.md` for the full AS↔RS contract (built by the portal team, consumed here), `docs/testing.md` for the test-layer overview, `docs/local-development.md` for running the RS locally, and `docs/mcp-widgets.md` for how the player and jobs cards behave across ChatGPT / Claude / Cursor / Grok (CSP, HLS routing, sizing, scrollbars).

## Common commands

```bash
# Install (editable, with dev extras)
uv venv && uv pip install -e ".[dev]"

# Lint
.venv/bin/ruff check src/ scripts/

# Run the server locally (needs every env var — see docs/local-development.md)
.venv/bin/qencode-mcp

# Regenerate the schema digest + index from the docs repo. Run this whenever
# transcoding.json changes upstream and commit the resulting files.
.venv/bin/python scripts/build_assets.py --docs-path /path/to/docs_getsby5
.venv/bin/python scripts/build_assets.py --check   # CI guard for staleness

# Generate a fresh ES256 signing key for the §6.2 portal bridge
.venv/bin/python scripts/oauth_generate_signing_key.py --out envconf/mcp_rs_key.pem

# Offline test suite (L1/L2/protocol/security; no network — see docs/testing.md)
.venv/bin/python -m pytest

# L3 integration against live QA (real portal + Qencode API; profile-aware launcher)
.venv/bin/python scripts/integration.py qa doctor   # preflight: env / PEM / JWKS / seed
.venv/bin/python scripts/integration.py qa all       # full suite (cheap + job-creating + e2e)

# L4 agent evals (LLM + local fake MCP; needs Claude Code CLI + CLAUDE_CODE_OAUTH_TOKEN)
.venv/bin/python scripts/l4.py eval --mode weekly --all
```

There is a full test suite on disk (`tests/unit`, `tests/protocol`, `tests/security`, `tests/integration`, plus `evals/`). The offline layers run via `pytest`; live QA integration (L3) runs through `scripts/integration.py`; LLM agent evals (L4) run through `scripts/l4.py`.

## Required environment

All listed vars are required at startup (see `src/qencode_mcp/config.py`); the process exits if any are missing.

| Var | Purpose |
| --- | --- |
| `AS_ISSUER` | OAuth Authorization Server issuer (e.g. `https://auth-qa.qencode.com`). Used as the JWT `iss` validator. |
| `MCP_RESOURCE_URL` | Public URL of this RS (e.g. `https://mcp-qa.qencode.com`). Used as JWT `aud` and the resource indicator. |
| `PORTAL_DERIVE_URL` | Portal-internal endpoint (`/internal/mcp/derive-session-token`) that exchanges a verified user for a short-lived Qencode session token. |
| `PORTAL_STORAGE_DERIVE_URL` | Optional. Portal-internal Media Storage endpoint (`/internal/mcp/derive-storage-access`). Defaults to `PORTAL_DERIVE_URL` with the path component swapped, so existing deployments need not set it. |
| `PORTAL_LIVESTREAM_DERIVE_URL` | Optional. Portal-internal live streaming endpoint (`/internal/mcp/derive-livestream-access`). Defaults to `PORTAL_DERIVE_URL` with the path component swapped. |
| `PORTAL_DERIVE_TIMEOUT` *(optional)* | HTTP timeout (seconds) for portal derive POSTs (session + storage). Default `30` so the RS outlasts the portal handler's ~20.5 s worst case. |
| `MCP_RS_PRIVATE_KEY_PEM` *or* `MCP_RS_PRIVATE_KEY_PEM_FILE` | ES256 private key the RS uses to sign per-request JWTs to the portal. Public key is published at `/.well-known/jwks.json`. |
| `AS_JWKS_URL` | Defaults to `{AS_ISSUER}/.well-known/jwks.json`. |
| `QENCODE_API_BASE` | Defaults to `https://api.qencode.com`. |
| `MCP_INSTANCE_ID`, `HTTP_HOST`, `HTTP_PORT` | Operational; defaults `mcp-default` / `0.0.0.0` / `8080`. |
| `QENCODE_PLAYER_LICENSE_KEY` *(optional)* | Fallback public player site-key when the portal returns no per-user key. No default in code — set per deployment. |
| `GLAMA_MAINTAINER_EMAIL` *(optional)* | Glama claim email (role mailbox) at `/.well-known/glama.json`; unset → 404. No hard-coded default. |

## Player widget cache keys (ChatGPT)

ChatGPT caches MCP tool lists and widget HTML hard. The cache key is `WIDGET_VERSION` in `widgets.py` — a hand-bumped literal. After any player/`open_player`/CSP/embed change:

1. Bump `WIDGET_VERSION` in the same change. Nothing busts the cache on its own.
2. Deploy, then in ChatGPT: connector **Refresh**, then a **new chat**.
3. Test HLS and MP4 in **both** ChatGPT and Claude — their sandboxes enforce opposite constraints (ChatGPT blocks `blob:` and needs the nested embed; Claude blocks `frame-src` and needs in-widget playback), so a fix for one has repeatedly broken the other.

See `.cursor/rules/player-widget-cache.mdc` (bump checklist) and `docs/mcp-widgets.md` (host matrix, CSP, Grok proxy). Do not append every past id to `PLAYER_WIDGET_LEGACY_URIS` — a URI template serves prior versioned URIs.

## Architecture

### Two-hop auth bridge (the load-bearing part)

A tool call traverses two trust boundaries, neither of which uses a static API key:

1. **Client → RS.** The MCP client presents a Bearer access token issued by the Qencode AS. `auth.QencodeTokenVerifier` (`src/qencode_mcp/auth.py`) pulls JWKS from the AS, caches it for 5 min, and validates RS256 signature + `iss` + `aud` + `exp`. `exp`, `iat`, `sub`, `aud`, `iss` are required, `exp - iat` is capped at 24 h (30 s leeway), and only JWKs with `kty=RSA` and `use`/`alg` absent or `sig`/`RS256` are used. The verified token is exposed via `mcp.server.auth.middleware.auth_context.get_access_token()` and carries custom claims (`sub`, `qencode.project_id`, `qencode.account_id`).
2. **RS → portal → Qencode API.** For every tool call, `bridge.derive_session_token(user_sub, project_id)` mints a *fresh, single-use* ES256 JWT (60 s TTL, `aud = PORTAL_DERIVE_URL`, `purpose=derive_session_token`) and POSTs to the portal's internal endpoint. The portal returns a short-lived Qencode `session_token` which the bridge caches in-process keyed by `(user_sub, project_id)` until 60 s before its expiry.

The `QencodeClient` (`client.py`) is stateless — it takes the session token per call. It never holds a Qencode API key; keys live in the portal and are never seen by this process.

**Media Storage bridge (QCD-4422).** Storage tools go through the *same* two-hop pattern but a different portal endpoint: `bridge.derive_storage_access(user_sub, project_id, op, **params)` mints a fresh ES256 JWT (`purpose=derive_storage_access`, `aud = PORTAL_STORAGE_DERIVE_URL`) and POSTs to the portal's `/internal/mcp/derive-storage-access`. Unlike sessions there is **no caching** (each op is distinct, presigned URLs are per-key). Bucket management (`list_buckets` / `create_bucket` / `list_objects`) is executed by the portal (returns JSON); `get_object` / `put_object` return short-lived presigned URLs. `download_url_to_bucket` fetches the source itself and streams the bytes to the presigned PUT via `storage.py::stream_source_to_presigned_put` — host-only signature, so it sends the body with **no** extra headers (a `Content-Type`/`x-amz-*` header breaks the signature). The presigned target is re-checked with `ssrf.assert_safe_storage_endpoint` (https + `*.qencode.com`) before streaming.

**Live streaming bridge.** Live tools (`server/livestream.py`) use the same grant and a third portal endpoint: `bridge.derive_livestream_access` mints a fresh ES256 JWT (`purpose=derive_livestream_access`, `aud = PORTAL_LIVESTREAM_DERIVE_URL`). The portal exchanges the live project's API key and never returns it. There is no live OAuth scope. A `503 live_project_busy` is retried once. Recoverable portal codes (`live_project_ambiguous`, `stream_active`, …) are returned as normal tool results so the host does not count them as failures; other non-200s raise `LivestreamError` (`error_category=live`).

### MCP surface — three layers

`src/qencode_mcp/server/` is a package (split for size): `app.py` builds the `MCPServer` instance and registers resources, `tools.py` holds the tools, `prompts.py` the prompts, `instructions.py` the `SERVER_INSTRUCTIONS` text. The package `__init__.py` preserves the old import contract (`from qencode_mcp.server import mcp, run, transcode_video, …`).

- **Tools** (`@mcp.tool`, in `server/tools.py` and `server/livestream.py`): transcoding — `transcode_video`, `start_encode2_raw`, `get_job_status`, `get_job_status_detailed`, `list_jobs`, `fetch_job_result`, `search_qencode_docs`, `fetch_qencode_doc` (each enforces scopes `transcoding:read` / `transcoding:write` via `_require_scope`); Media Storage (QCD-4422) — `list_buckets`, `create_bucket`, `list_objects`, `get_download_url`, `download_url_to_bucket`; live streaming — `list_live_projects`, `get_live_project`, `create_live_project`, `list_live_streams`, `get_live_stream`, `create_live_stream`, `update_live_stream`, `delete_live_stream`, `start_live_stream`, `stop_live_stream`, `get_live_stream_key`, `add_playback_id`, `remove_playback_id`, `add_simulcast_target`, `remove_simulcast_target`, `get_live_stream_health`. **The storage and live tools deliberately do NOT call `_require_scope`** — per the portal decision they ride on the existing MCP grant (no `storage:*` or live OAuth scope, to avoid forcing re-consent). They still call `_user_context()`.
  - **MANDATORY for every tool (S1 — hard gate for Claude Connectors + ChatGPT Apps):** register it with `annotations=_annot("<Human Readable Title>", <hint_set>)`. The `title` is required by directory review (a tool without one is rejected) and is distinct from the snake_case `name`. Pick the hint set by behavior: `_WRITE_OPEN` (creates/modifies remote state), `_READ_OPEN` (read-only network call, safe to retry), or `_READ_LOCAL` (read-only, no external calls). Never pass a bare/underscore-prefixed dict — always the `ToolAnnotations` from `_annot(...)`. When you add a tool, also add its name + the four hint keys to `tests/protocol/annotations.expected.json`, or the discovery test fails. This applies even when the request doesn't mention it — a new tool without a `title` + hints is incomplete.
- **Resources** (`qencode://...`): registered programmatically by `_register_resources()` in `server/app.py`, which walks `docs.RESOURCES` and binds each `DocEntry` into a `FunctionResource` with a default-arg lambda — the late-binding gotcha is real, don't refactor it into a comprehension without the default-arg.
- **Prompts** (`@mcp.prompt`, in `server/prompts.py`): 40 slash-commandable recipe templates (`encode_hls_abr`, `encode_mp4_ladder`, `extract_audio`, `generate_thumbnails`, `transcribe`, `encode_dash_abr`, `encode_av1`, the DRM variants, …). Each emits a `UserMessage` that tells the agent to read the canonical recipe resource then submit via `start_encode2_raw`. Live streaming has `qencode://docs/livestream` and no prompt.

### Knowledge base (`src/qencode_mcp/docs/`)

This is the project's product, not just dev documentation. The bulk of the value the MCP provides to agents lives here:

- `best-practices.md`, `storage.md`, `gotchas.md`, `error-codes.md` — top-level reference, exposed at `qencode://docs/<name>`.
- `recipes/*.md` — one per supported feature flow (HLS ABR, MP4 ladder, AV1, DRM variants, thumbnails, STT, stitching, callbacks, …). Exposed at `qencode://recipe/<slug>`.
- `schema-digest.md` and `schema-index.json` — **generated**, do not edit. Produced by `scripts/build_assets.py` from `docs_getsby5/src/data/api/transcoding.json` in the docs repo. `--check` enforces freshness.

`docs.py` builds a URI → `DocEntry` map at import time, extracts frontmatter / first-paragraph summaries, and provides a tiny keyword search (`search_qencode_docs` tool wraps it). Tag extraction is intentionally hard-coded — adding a new feature keyword means editing the `_build_tags` keyword list.

### Server instructions

The big triple-quoted `SERVER_INSTRUCTIONS` constant in `src/qencode_mcp/server/instructions.py` is shipped to every client as the MCP server's `instructions` field. It encodes the **composition defaults** (`encoder_version: 2`, `resolution` over `height`, `libfdk_aac`, `optimize_bitrate` over `two_pass`, where per-rendition params belong in ABR, destination behavior, etc.). When you change defaults, update *both* `SERVER_INSTRUCTIONS` *and* `docs/best-practices.md` — they overlap deliberately and must stay in sync.

## Non-obvious behaviors to preserve

- **`client.start_encode2` auto-wraps the inner query in `{"query": {...}}`.** The raw Qencode API requires this outer wrapper and returns error 19 without it. Both `transcode_video` (passes a bare `{"source", "format"}`) and `start_encode2_raw` (passes whatever the caller built) flow through the same wrap-once-if-needed check — don't move the wrapping into the tool layer.
- **`/v1/status` is queried with `task_tokens` (plural) and returns a `{statuses: {token: ...}}` map** — `client.status` unwraps the single entry transparently. Don't "fix" the singular vs. plural mismatch.
- **The HTTP client retries `RemoteProtocolError` / `ReadError` / `ConnectError` once with a 500 ms delay.** This is intentional — the Qencode API occasionally drops connections during long status polls.
- **`TransportSecuritySettings.allowed_hosts`** is derived from `MCP_RESOURCE_URL`. If you change deployment hostnames, the streamable-HTTP transport will reject requests with `Bad Request` until this matches.
- **The transport runs `stateless_http=True` + `json_response=True` via `streamable_http_kwargs()` / `run()`. Do not revert it to MCPServer's stateful default, and do not wrap `streamable_http_app` without forwarding `*args, **kwargs` — that silently drops the flags.** A stateful `mcp-session-id` lives in one process's RAM, so every deploy 404s live clients, and Claude Desktop's Connectors page does not echo the id at all. Runtime deps are exact pins in `pyproject.toml` (`mcp==2.2.0` and its tree) so a fresh `pip install -e .` matches QA / stage / prod. That SDK accepts protocol revision `2026-07-28`. On that revision `clientInfo` can ride in `_meta` per request; host gates still keep the User-Agent fallback (`_client_identity` in `server/tools.py`).
- **Jenkins copies code and restarts; it does not recreate `.venv`.** After this pin, deploy the code first, then recreate the venv (`pip install -e .`) so `pip show mcp` is 2.2.0. Upgrading the venv before this code is on the host crashes (`ModuleNotFoundError: mcp.server.fastmcp`); deploying this code onto the old 1.28 venv crashes the other way. `.env` / nginx / systemd stay unchanged.
- **`run()` swallows `QencodeAPIError` into `SystemExit`** so server startup failures surface as a clean exit code rather than a traceback. Don't catch this exception in handlers — let it bubble.

## Repo conventions

- Python 3.10+, ruff (line length 100, rules `E,F,I,UP,B,SIM`).
- Package layout: source under `src/qencode_mcp/`, distributed as a wheel via hatchling. Console script `qencode-mcp` → `qencode_mcp.__main__:main`.
- `from __future__ import annotations` is the norm; favor `dict[str, Any]` over `Dict[str, Any]`.
- The `mcp` SDK exposes types we depend on (`MCPServer`, `TokenVerifier`, `AccessToken`, `FunctionResource`, `Message`/`UserMessage`); pin to `mcp==2.2.0` (full runtime tree is exact-pinned in `pyproject.toml`).
