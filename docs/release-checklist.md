# Release Checklist — qencode-mcp

**Status:** LIVING DOCUMENT. Strike through ([s]old[/s]) rather than deleting
items so the breadcrumb of "what we used to require, and why" survives.

This is the pre-release gate. Run **every** item on this list before tagging
a new version. Each item is structured as:

* Section heading — what's being gated.
* `Trigger:` who/when.
* `How:` exact command(s) or steps.
* `Pass criterion:` what "green" looks like.
* `If red:` what to do (always: don't tag).

---

## 1. Deterministic suite (L1 + L2)

* **Trigger:** maintainer, on the release-candidate commit.
* **How:**
  ```bash
  export NO_NETWORK=1
  pytest -q --cov --cov-report=term --cov-report=json --cov-fail-under=85
  python scripts/coverage_per_file.py
  ```
* **Pass criterion:** exit 0 from both commands. Project-wide coverage
  >= 85%; per-file thresholds met (or explicitly accepted in
  `PER_FILE_OVERRIDES`).
* **If red:** fix or revert. Never release with a red unit suite.

---

## 2. Flake check (pre-release sanity)

* **Trigger:** maintainer, on the release-candidate commit, AFTER (1) passes.
* **How:**
  ```bash
  python scripts/flake_check.py --runs 50
  ```
* **Pass criterion:** 50/50 runs pass (docs/testing.md §"L2 done checklist"
  target: "no flakes over 50 consecutive shuffled runs").
* **If red:** capture the failing seed printed in the summary, reproduce
  with `pytest -p randomly --randomly-seed=<seed>`, fix, re-run from the
  top. A flake is a blocker — don't release.

---

## 3. Schema / description snapshots

* **Trigger:** maintainer, on the release-candidate commit.
* **How:**
  ```bash
  pytest -q tests/protocol/test_schemas_snapshot.py \
            tests/protocol/test_prompts.py::test_prompts_list_matches_snapshot \
            tests/protocol/test_tool_description_hashes.py
  ```
* **Pass criterion:** all snapshots match. Any drift surfaces as a clear
  diff in the test output.
* **If red:** check whether the change is INTENTIONAL.
  * If yes — regenerate the relevant snapshot, bump the connector
    version per `README.md` §"Versioning policy" in the same PR, then
    re-run.
  * If no — revert the change.

---

## 4. L3 smoke against staging

* **Trigger:** maintainer, on the release-candidate commit. Skip ONLY if
  the change has no API surface impact (docs-only, comments-only) AND
  the most recent main-branch L3 run was green.
* **How:**
  ```bash
  L3_INTEGRATION=1 python scripts/integration.py smoke
  ```
* **Pass criterion:** every `l3_smoke`-marked test passes against
  `mcp-qa.qencode.com`. See `tests/integration/README.md` for envvar
  setup.
* **If red:** check the portal-qa and api-qa health pages. If portal
  is degraded, coordinate with the portal team (see
  `tests/integration/ASSUMPTIONS.md` §"Portal /internal/...").
  Don't release until staging is green.

---

## 5. Manual Claude Desktop smoke

The deterministic suite asserts the wire contract, but a real MCP host
exercises code paths (transport handshake, prompt UX, resource menu) that
no automated harness covers end-to-end. This step catches "looks fine
in pytest, broken in actual Claude" regressions BEFORE users see them.

* **Trigger:** maintainer, on the release-candidate commit, AFTER (4)
  is green.
* **Setup (one-time per host):**
  1. Install/update the candidate build locally (`uv pip install -e .`).
  2. Configure Claude Desktop's MCP client to connect to the local
     server (see README §"Connect a client" → "claude.ai (web) and
     Claude Desktop").
  3. Confirm the server starts cleanly: every required env var
     (`AS_ISSUER`, `MCP_RESOURCE_URL`, `PORTAL_DERIVE_URL`,
     `MCP_RS_PRIVATE_KEY_PEM*`) is set; `qencode-mcp` exits 0 on
     `--help` and stays running on plain `qencode-mcp`.
* **Steps:**
  - [ ] **Initialize / discovery.** Open Claude Desktop, attach the
        local MCP. Verify in the MCP inspector / tools menu:
    - At least one tool is listed (`transcode_video`, `get_job_status`,
      `list_jobs`, `start_encode2_raw`, `search_qencode_docs`,
      `fetch_qencode_doc`).
    - At least one prompt is listed (the slash menu shows ≥1 entry
      with a non-empty description).
    - At least one resource is listed (`qencode://docs/best-practices`
      should be visible).
  - [ ] **Run prompt #1 — `encode_hls_abr`.** Pick the slash command,
        fill `source` with a known QA test URL and `destination_url`
        with the QA bucket prefix. Claude should:
    1. Call `fetch_qencode_doc("qencode://recipe/hls_abr")`.
    2. Build a `query` object with the canonical HLS ABR shape.
    3. Submit via `start_encode2_raw` and return a `task_token`.
  - [ ] **Run prompt #2 — `extract_audio`.** Same shape, with default
        `output_format=mp3`. Verify the resulting `query` has
        `format: [{output: "mp3", ...}]` (NOT `format: "mp3"`).
* **Pass criterion:** both prompts produce a valid `task_token` and the
  query payload matches the recipe (no `format` vs `output` inversion,
  no missing required fields).
* **If red:** investigate whether it's
  * a wording regression in `server/instructions.py` or a recipe
    (agent picked the wrong shape) → fix and re-run from (1);
  * a transport bug (`Bad Request` on every call) → check
    `TransportSecuritySettings.allowed_hosts` matches the deployment
    hostname (see `CLAUDE.md` §"Non-obvious behaviors");
  * a portal regression → coordinate with portal team.

---

## 6. Versioning & changelog

* **Trigger:** maintainer, AFTER all the above are green.
* **How:**
  1. Decide the bump per `README.md` §"Versioning policy" (Major /
     Minor / Patch).
  2. Update the connector version together in `pyproject.toml`
     `[project].version`, `src/qencode_mcp/__init__.py` (`__version__`),
     `server.json`, and `.grok-plugin/plugin.json`.
  3. Add the version + date to `CHANGELOG.md` (create if missing) with:
     * What changed at the tool / prompt / resource surface.
     * Which snapshots were regenerated.
     * Any breaking-change migration notes.
  4. Tag in git: `git tag -a vX.Y.Z -m "Release vX.Y.Z"`.
* **Pass criterion:** the same version in `pyproject.toml`,
  `__version__`, `server.json`, `.grok-plugin/plugin.json`,
  `CHANGELOG.md`, and the git tag. Policy:
  `README.md` §"Versioning policy".
* **If red:** never release with a version mismatch.

---

## 7. Deploy + post-deploy smoke

* **Trigger:** maintainer, after deployment to QA / production.
* **How:**
  ```bash
  L3_INTEGRATION=1 pytest -q tests/integration/test_prod_smoke.py
  ```
  Or for QA-only deploy, the `l3_smoke` selector via `scripts/integration.py`.
* **Pass criterion:** server responds to `initialize`, `tools/list`, and
  one read-only tool call (`search_qencode_docs`) against the deployed
  endpoint.
* **If red:** roll back. The pre-deploy checklist is supposed to catch
  this; a failure here means production hit a code path that staging
  did not — capture the diff and add a regression test (most likely L3)
  before re-attempting.
