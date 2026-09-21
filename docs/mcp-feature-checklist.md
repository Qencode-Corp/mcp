# MCP feature documentation checklist

**Status:** LIVING DOCUMENT. Reuse this list whenever a new Transcoding API
feature ships and must be discoverable via the MCP connector (Claude / Cursor /
ChatGPT Apps). Prefer extending existing tools (`start_encode2_raw` /
`transcode_video`) over adding a new MCP tool unless the feature needs a
distinct auth path or non-query surface.

Official product docs (prod + QA) are the source of truth for parameters and
behavior. MCP recipes translate those into agent-ready JSON + gotchas.

---

## When to use this checklist

* New format flag / query attribute (e.g. `vr_mode`, `ai_upscale`, `hdr_to_sdr`)
* New output type (`video_intelligence`, `ai_detection`, …)
* Behavior change that agents routinely get wrong (wrong field level, wrong
  sibling feature)

Skip if the change is purely internal (auth, transport, observability) with no
composition impact.

---

## Checklist

### 1. Confirm upstream docs

- [ ] Prod tutorial / API page exists and matches QA (or note intentional drift)
- [ ] Parameter name, allowed values, encoder version, and placement
      (`format[]` vs `stream[]` vs query top-level) are clear
- [ ] Capture the canonical URL in the recipe frontmatter `based_on:`

### 2. Recipe (required)

- [ ] Add `src/qencode_mcp/docs/recipes/<slug>.md` with YAML frontmatter:
      `recipe`, `title`, `when_to_use`, `output_count`, `needs_destination`,
      optional `based_on`
- [ ] Include at least one ready-to-paste `{"query": {...}}` example with
      composition defaults (`encoder_version: 2`, `libfdk_aac`,
      `optimize_bitrate`, etc.)
- [ ] Document ABR placement if relevant (format vs each `stream[]`)
- [ ] Disambiguate near-miss sibling features (link both ways)
- [ ] Schema pointers + Gotchas sections
- Recipes auto-register via `docs.py` — no manual `RESOURCES` edit

### 3. Search discoverability

- [ ] Ensure `_build_tags` in `src/qencode_mcp/docs.py` includes keywords
      agents will type (parameter name, product name, synonyms). Tag list is
      hard-coded — new feature keywords must be added explicitly
- [ ] Spot-check: `search_qencode_docs("<feature keywords>")` ranks the new
      recipe above unrelated hits

### 4. Agent instructions + prompts

- [ ] Mention the feature in `SERVER_INSTRUCTIONS` workflow / prompts list
      (`src/qencode_mcp/server/instructions.py`) when it is a major workflow
- [ ] Add an `@mcp.prompt` in `server/prompts.py` that points at the recipe
      (unless the feature is only a modifier already covered by another prompt)
- [ ] If a sibling prompt exists, update its description so agents do not
      confuse the two
- [ ] Regenerate `tests/protocol/prompts_list.snapshot.json` after prompt
      changes (see `test_prompts.py` docstring)

### 5. Cross-refs (as needed)

- [ ] `gotchas.md` — when two similarly named features collide or placement
      is easy to get wrong
- [ ] Sibling recipes / related output types (e.g. `ai_detection` + `vr_mode`)
- [ ] `best-practices.md` — only if the feature changes a composition default
- [ ] Schema digest / index — only via `scripts/build_assets.py` when
      `transcoding.json` in the docs repo already lists the attribute
      (**do not hand-edit** generated schema files)

### 6. Tools

- [ ] Default: **no new MCP tool** — document composition on existing
      `start_encode2_raw` / `transcode_video`
- [ ] Update a tool docstring only if agents must learn a hard validation
      rule that belongs in the tool (e.g. required sibling fields). Prefer
      recipe + gotchas for soft guidance
- [ ] If a tool **is** added: annotations via `_annot(...)`, scopes,
      `tests/protocol/annotations.expected.json`, tools_list snapshot /
      description hashes, contract schema under `tests/integration/contract/`

### 7. Verify discovery (acceptance)

- [ ] Offline: import / unit search returns the recipe; prompt list includes
      the new prompt; `pytest` protocol + unit suites green
- [ ] Live MCP (Claude / Cursor against QA or local RS): ask to “use VR Mode /
      flatten VR / …” (or the new feature name) → agent calls
      `search_qencode_docs` → `fetch_qencode_doc` → submits correct JSON via
      `start_encode2_raw` (or `transcode_video`)
- [ ] Confirm the agent does **not** pick the sibling recipe when intent is
      unambiguous

### 8. Ticket hygiene

- [ ] Link prod + QA doc URLs in the PR
- [ ] Note “no new tool” (or justify one) in the PR summary
- [ ] Bump connector version per README versioning policy when prompts /
      tool descriptions change in a way clients notice

---

## Minimal template (flag-on-format features)

Good models in-tree: `hdr_to_sdr.md`, `ai_upscaling.md`, `vr_mode.md`.

```text
1. Official tutorial → copy params + placement rules
2. New recipe with when_to_use that states the NON-goal (sibling feature)
3. Tags in docs.py
4. Gotcha section if a sibling exists
5. Prompt + instructions prompt list
6. Snapshot regen + search smoke
```
