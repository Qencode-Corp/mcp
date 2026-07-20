# Changelog

All notable changes to the **MCP connector surface** (tools, resources, prompts, OAuth scopes, protocol version support) are documented here. The connector follows [SemVer](README.md#versioning-policy). Qencode HTTP API changes are out of scope.

## [Unreleased]

### Documentation

- Align README, `docs/testing.md`, and knowledge base with current MCP surface (21 prompts, L5 security layer, Jenkins CI).
- Add `docs/local-development.md` runbook for local RS startup.
- Fix `error-codes.md` MCP context; add DASH variant notes to `hls_abr` recipe.
- Remove unused `Jenkinsfile.integration`, `Jenkinsfile.eval`, and GitHub Actions workflows; document single Jenkins job (`mcp_automated_tests` / `Jenkinsfile.manual`).

## [0.1.0] — 2026-06-01

Alpha release on QA (`https://mcp-qa.qencode.com/mcp`).

### Added

- Six MCP tools: `transcode_video`, `start_encode2_raw`, `get_job_status`, `wait_for_job`, `search_qencode_docs`, `fetch_qencode_doc`.
- Knowledge base: four reference docs, schema digest, 20 feature recipes (`qencode://...` resources).
- Twenty-one slash-command prompts covering ABR, DRM, thumbnails, STT, stitching, callbacks, and more.
- OAuth 2.1 streamable HTTP transport with portal session-token bridge.
- Offline test suite (L1 protocol, L2 unit, L5 security) and L3 integration against live QA.

[Unreleased]: https://github.com/Qencode-Corp/qencode-mcp/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/Qencode-Corp/qencode-mcp/releases/tag/v0.1.0
