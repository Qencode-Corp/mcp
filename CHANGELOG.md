# Changelog

All notable changes to the **MCP connector surface** (tools, resources, prompts, OAuth scopes, protocol version support) are documented here. The connector follows [SemVer](README.md#versioning-policy). Qencode HTTP API changes are out of scope.

## [Unreleased]

## [1.2.0] — 2026-09-21

### Added

- Inline UI widgets (MCP Apps): `open_player` renders a video player for a job
  output — progressive MP4/WebM as well as HLS and DASH manifests — and
  `list_jobs` renders a jobs card with status badges, filters, expandable rows,
  and output URLs. The card polls itself while any job is still running, backed
  by `refresh_jobs`.
- `fetch_job_result` reads the contents of an analysis result file (transcript,
  VMAF report, metadata, categorization) so the agent can summarise it instead
  of handing over a bare URL.
- Recipes and prompts for the newer Qencode features: AI upscaling, LCEVC,
  smart crop, smart thumbnails, waveform, VR mode, 360 metadata, video
  intelligence, AI-generated detection, forensic watermarking, DoveRunner DRM,
  and remux/repack. The knowledge base is now 37 recipes and 40 prompts.
- Catalog-only `qencode-mcp-inspect` stdio entrypoint and Dockerfile so Glama
  Servers can score `tools/list` without OAuth. Not a client transport; every
  `tools/call` is refused. See `docs/glama-release.md`.

### Changed

- `wait_for_job` is now a deprecated tombstone: it returns immediately and
  points at `list_jobs`. It no longer polls. The tool stays registered so older
  conversations do not hit "tool not found".
- Runtime dependencies are exact pins (`mcp==2.2.0` and its tree) so a fresh
  `pip install -e .` resolves identically across environments. The transport
  runs stateless streamable HTTP with JSON responses.
- Every tool carries a human-readable `title` plus behaviour hints
  (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`), as
  required by the Claude and ChatGPT directory reviews.

### Fixed

- `/.well-known/glama.json` no longer falls back to an address baked into the
  source. Set `GLAMA_MAINTAINER_EMAIL` (or `GLAMA_MAINTAINER_EMAILS`); with
  neither set the endpoint returns 404.

## [1.1.0] — 2026-07-24

### Added

- Media Storage tools: `list_buckets`, `create_bucket`, `list_objects`, `get_download_url`, `download_url_to_bucket` — bucket management plus presigned-URL ingest, riding the existing MCP OAuth grant (no new scope).
- `get_job_status_detailed` tool for per-rendition progress.

### Changed

- Align README, `docs/testing.md`, and knowledge base with current MCP surface (21 prompts, L5 security layer, Jenkins CI).
- Add `docs/local-development.md` runbook for local RS startup.
- Fix `error-codes.md` MCP context; add DASH variant notes to `hls_abr` recipe.
- Remove unused `Jenkinsfile.integration`, `Jenkinsfile.eval`, and GitHub Actions workflows; document single Jenkins job (`mcp_automated_tests` / `Jenkinsfile.manual`).

### Fixed

- `server.json` registry metadata: corrected the `website_url` field casing (previously `websiteUrl`, which the registry silently dropped) and added the `repository` link. Supersedes the registry-only `0.1.1` metadata entry.

## [0.1.0] — 2026-06-01

Alpha release on QA (`https://mcp-qa.qencode.com/mcp`).

### Added

- Six MCP tools: `transcode_video`, `start_encode2_raw`, `get_job_status`, `wait_for_job`, `search_qencode_docs`, `fetch_qencode_doc`.
- Knowledge base: four reference docs, schema digest, 20 feature recipes (`qencode://...` resources).
- Twenty-one slash-command prompts covering ABR, DRM, thumbnails, STT, stitching, callbacks, and more.
- OAuth 2.1 streamable HTTP transport with portal session-token bridge.
- Offline test suite (L1 protocol, L2 unit, L5 security) and L3 integration against live QA.
