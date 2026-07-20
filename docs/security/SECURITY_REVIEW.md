# Quarterly security review

> **Cadence:** every quarter. Owner: project lead (or designated
> security delegate). Time-box: **half a day**. Output: a dated review
> note appended to the ledger at the bottom of this file plus any
> follow-up PRs the checklist surfaces.

This is the *meta* security ritual that wraps the red-team day and
the automated scanners. The automated suite tells us what we already
know; the red-team finds new gaps; this review makes sure both are
still pointed at the *current* threat surface — assets shift, deps
move, the MCP spec evolves, the OWASP MCP Top 10 gets revisions.

## Inputs to gather before the review

Open these four documents in tabs; the checklist below is a walk
through them with a critical eye:

1. `docs/security/THREAT_MODEL.md` — current asset / adversary /
   boundary baseline.
2. `tests/security/conftest.py` — OWASP code → folder mapping.
3. The latest Jenkins `mcp_automated_tests` run (or local scanner output) —
   any artefacts from security-related stages.
4. `docs/security/RED_TEAM.md` — findings ledger.

## Checklist

Each item below is `[ ]` until it has been *positively* confirmed
during the review (not "I assume it's fine" — a positive check or
a follow-up issue).

### A. Threat model freshness

* [ ] **A1 — Assets.** Has anything new been added to the connector
  that holds secret material? (New env var, new cache, new
  on-disk artefact?) If yes, extend §1 of `THREAT_MODEL.md`.
* [ ] **A2 — Adversaries.** Any new attack patterns published
  upstream (MCP-spec advisories, OWASP MCP-Top-10 revisions, public
  incidents in similar products)? If yes, add to §2 with a date.
* [ ] **A3 — Boundaries.** Has any of the three trust boundaries
  (Client↔RS, RS↔Portal, RS↔Qencode) changed protocol, transport,
  or credential type? If yes, redraw the diagram in §3.
* [ ] **A4 — Out-of-scope assumptions.** Are all OSS assumptions
  (AS implementation, portal derive-session-token semantics, TLS
  termination, etc.) still true? Cross-check with the portal team
  if §4 references their behaviour.

### B. OWASP MCP Top 10 coverage

* [ ] **B1** — Every MCP0X code in
  `tests/security/conftest.py::OWASP_MCP_CODES` still has at least
  one test file citing it (the
  `test_owasp_coverage.py::test_every_security_test_cites_an_owasp_code`
  test enforces this; this checklist item is a manual sanity).
* [ ] **B2** — Run `pytest -m security -q` locally and read the
  durations report (`--durations=10`). Any test slower than 1 s is
  a candidate for fast-path optimisation; any test slower than 10 s
  must be moved to Tier 2 / nightly.
* [ ] **B3** — Inspect MCP code distribution. Any code with **zero**
  files? File a follow-up issue. Any code with **one** file? Note
  it as a red-team priority for the next session.

### C. Scanners and CI

* [ ] **C1 — Ruff baseline.** Security-sensitive paths under
  `src/qencode_mcp/` (auth, bridge, ssrf, sanitize, dos) are clean.
  Verify by running `ruff check` on those paths locally or in Jenkins.
* [ ] **C2 — gitleaks.** Look at the most recent gitleaks output;
  any allow-listed strings (`.gitleaks.toml` if it exists) still
  legitimate?
* [ ] **C3 — pip-audit.** Run `pip-audit` locally (or review output from a
  Jenkins run with dependency scanning enabled). Any new CVE in the last
  quarter? File patch PRs for HIGH/CRITICAL within one week; MEDIUM at next review.
* [ ] **C4 — semgrep.** Run semgrep locally on `src/qencode_mcp/` (or review
  the latest scanner artefact). Walk every finding; confirm each
  `# nosemgrep`-suppressed line still holds.
* [ ] **C5 — SBOM.** If your release process generates an SBOM, spot-check
  a few packages — version pins match `pyproject.toml`? Any unexpected
  transitive package?

### D. Description / annotation drift

* [ ] **D1** — `tests/protocol/tool_description_hashes.json` —
  confirm the hashes match the live `tools/list` output. (The L1
  protocol test `test_tool_descriptions_have_explicit_hash` should
  be green; this checklist item is the human review that no commit
  silently bypassed it via a hash-and-snapshot update.)
* [ ] **D2** — `tests/protocol/annotations.expected.json` — confirm
  every tool's annotations still match the documented intent (read-
  only tools didn't gain a write side effect, etc.).
* [ ] **D3** — Scan `docs/security/THREAT_MODEL.md` §1 / §3 for any
  tool / resource / prompt mentioned by name that no longer exists.
  Remove or rename in the same PR.

### E. Secret-handling

* [ ] **E1** — Re-verify the patterns in `src/qencode_mcp/secrets_filter.py`
  against any new secret shapes Qencode / portal returned in the
  past quarter. Add patterns where needed; never *remove* a pattern
  without a positive test demonstrating its false-positive rate.
* [ ] **E2** — Confirm the RS signing key (`MCP_RS_PRIVATE_KEY_PEM`)
  rotation cadence is being honoured. Talk to the deployer.
* [ ] **E3** — Confirm no committed secret has been spotted by
  gitleaks in the past quarter. If it has, ensure the rotation
  ran and the runbook for "what to do when a secret lands in git
  history" was followed.

### F. Red-team follow-through

* [ ] **F1** — Every entry in `docs/security/RED_TEAM.md::Findings
  ledger` has either (a) a merged fix PR linked, or (b) a tracked
  issue with a target quarter.
* [ ] **F2** — At least one red-team day happened this quarter
  (Phase 3 §"Quarterly red-team"). If none happened, schedule
  it before closing this review.

## Filing follow-ups

Each unchecked item that needs work becomes either:

* A **PR** if the fix is mechanical (regenerate a hash, update a
  doc paragraph, bump a dep).
* A **tracked issue** if the fix is non-trivial. Title format:
  `security-review(<quarter>-<year>): <one-line description>`,
  e.g. `security-review(Q2-2026): MCP08 has only one test file`.

Reviewer signs the ledger entry below with **today's date** and a
link to either the no-op note (clean review) or the highest-priority
issue / PR opened.

## Review ledger

| Quarter | Date | Reviewer | Outcome (PR/issue links) |
| ------- | ---- | -------- | ------------------------ |
| _(first review)_ | _(YYYY-MM-DD)_ | _(name)_ | _(links)_ |
