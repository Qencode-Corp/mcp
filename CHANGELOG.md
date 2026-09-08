# Changelog

All notable changes to the **MCP connector surface** (tools, resources, prompts, OAuth scopes, protocol version support) are documented here. The connector follows [SemVer](README.md#versioning-policy). Qencode HTTP API changes are out of scope.

## [Unreleased]

### Added

- Catalog-only `qencode-mcp-inspect` stdio entrypoint and Dockerfile so Glama
  Servers can score `tools/list` without OAuth. Not a client transport; every
  `tools/call` is refused. See `docs/glama-release.md`.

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
