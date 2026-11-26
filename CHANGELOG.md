# Changelog

All notable changes to the **MCP connector surface** (tools, resources, prompts, OAuth scopes, protocol version support) are documented here. The connector follows [SemVer](README.md#versioning-policy). Qencode HTTP API changes are out of scope.

## [Unreleased]

## [1.3.0] — 2026-11-26

### Added

- Live streaming on the existing MCP sign-in: projects, streams, ingest key,
  playback ids, simulcast, and health. No separate live OAuth scope.

### Removed

- The deprecated `wait_for_job` tombstone. Use `list_jobs` to follow a job.

### Security

- Access tokens must carry `exp`, `iat`, `sub`, `aud`, and `iss`; `sub` must be
  non-empty and `exp - iat` at most 24 h. JWKS keys whose `use`, `alg`, or `kty`
  is not an RS256 signing key are ignored. Rejections are logged as
  `invalid_claims`.
- Bump `pyjwt` 2.13.0 → 2.15.0, `certifi` 2026.7.22 → 2026.10.23 (revoked
  emSign root), `opentelemetry-api` 1.44.0 → 1.45.2. Dev extras are now exact
  pins. Add `pip-audit` (`scripts/pip_audit.py` + allow-list) to the offline
  test run.

### Documentation

- Document Media Storage, playback, and live streaming in the README, the
  local-dev env table, and the OAuth bridge spec. Prompt count is 40. Live
  streaming has a doc and no prompt.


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
