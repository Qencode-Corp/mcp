# MCP Apps widgets — host observations, CSP, sizing

This is the working notes for the two UI cards we ship over MCP Apps:
the **player** (`open_player` → `src/qencode_mcp/server/widgets.py`) and the
**jobs list** (`list_jobs` → `src/qencode_mcp/server/jobs_widget.py`).

Agent-facing recipes live under `src/qencode_mcp/docs/`. This file is for
humans (and agents) changing widget HTML, CSP `_meta`, `/player-embed.html`,
or `open_player` / `list_jobs`. The short operational checklist that must fire
on every such change is `.cursor/rules/player-widget-cache.mdc`.

If a bug shows up on **both** cards, it is host chrome by definition: the two
templates share no HTML, CSS, or sizing code. Check the other card before
editing either.

---

## What a widget is here

MCP Apps (SEP-1865 / `text/html;profile=mcp-app`) lets a tool return a
structured result that the host renders inside a sandboxed iframe instead of
dumping JSON. The wiring is:

1. The tool advertises `_meta.ui.resourceUri` (and the ChatGPT alias
   `_meta["openai/outputTemplate"]`) pointing at a `ui://` resource.
2. The host fetches that HTML, puts it in an iframe, and pipes the tool
   output in (`window.openai.toolOutput` on ChatGPT; MCP Apps
   `ui/notifications/tool-result` / `openai:set_globals` elsewhere).
3. The page talks back with `postMessage` JSON-RPC:
   `ui/initialize` → `ui/notifications/initialized`,
   `ui/notifications/size-changed`, `tools/call`, `ui/open-link`.

No Qencode API key, bearer, or portal session ever reaches the iframe. The
player gets a public site-key (`license_key`) and a playback URL. The jobs
card gets job ids, status strings, and https output URLs already returned by
`/v1/status`. Untrusted strings (`error_description`, filenames) are
HTML-escaped; `<qencode_untrusted>` wrappers are stripped before display.

The jobs card also polls a **second** tool, `refresh_jobs`, which has **no**
widget template. That is deliberate: ChatGPT remounts the iframe on every
`list_jobs` and then rebinds `toolOutput` to the *first* snapshot (often
`queued` / 0%). The card ignores later replays of that snapshot, keeps the
loader up until `refresh_jobs` returns, and persists terminal rows in
`window.openai.widgetState` so a `completed` job cannot walk back to
`downloading`.

---

## Host matrix

Identities are matched as **substrings** of
`clientInfo.name` + `User-Agent`. Under `stateless_http=True` the session is
gone by the time a tool runs, so the User-Agent is the half that actually
survives (`_client_identity()` in `tools.py`). In-iframe detection (jobs
card only) uses `navigator.userAgent` / `document.referrer` /
`location.ancestorOrigins`.

| Host | How we recognise it | Playback CSP | HLS path | Sizing notes |
| ---- | ------------------- | ------------ | -------- | ------------ |
| **ChatGPT** | `openai`, `chatgpt` in UA (`openai-mcp/1.0.0`) | Fixed exact Qencode-origin `openai/widgetCSP` | MP4/WebM in-widget. HLS/DASH shows a short note instead of a player | Honors `size-changed`. Aggressive `ui://` cache. Remounts jobs iframe. |
| **Codex** | `codex` (same OpenAI Apps iframe family) | Same as ChatGPT | Same as ChatGPT | Same CSP constraints as ChatGPT. |
| **Claude** | `Claude-User`, `claude-code/` | Strict `ui.csp` | In-widget MSE (`blob:` granted; `frame-src` blocked) | Ignores `size-changed` in some builds; reads `documentElement` height from a same-origin `blob:` URL ([claude-ai-mcp#69](https://github.com/anthropics/claude-ai-mcp/issues/69)). Holds the iframe hidden until `ui/notifications/initialized`. Rejects a server-supplied `ui.domain`. |
| **Cursor** | `Cursor/<ver>` UA; in-iframe `cursor/`, `cursor.com`, `vscode-webview` | Strict `ui.csp` (same as Claude) | In-widget MSE | Shrink animation lands 1–2 px short → jobs card pads the **reported** height by 8 px (`SIZE_PAD`), Cursor only. Widgets start **collapsed** in the tool-call block; tools return `client_note` so the agent tells the user to expand it. |
| **Grok** | `grok` in UA; in-iframe `anc=` / `ref=` `mcp-sandbox.grokusercontent.com` | Fixed exact Qencode-origin list (enforced by server gate) | In-widget MSE (`blob:` works; nested embed not required) | Honors `size-changed` to the pixel. Double-iframe proxy omits `display:block` on the inner frame — see [Grok](#grok-sandbox-proxy-qcd-4790). Host is otherwise known-buggy ([ext-apps#750](https://github.com/modelcontextprotocol/ext-apps/issues/750)). |
| **Unknown** | anything else | Fixed exact Qencode-origin list | In-widget | All unlisted URLs are rejected before the widget is rendered. |

Claude and ChatGPT enforce **opposite** CSP constraints. A fix for one has
repeatedly broken the other. After any player / CSP / embed change, test HLS
**and** MP4 on **both**.

Grok is like Claude for *HLS*: `blob:` works in-widget, so
`prefer_nested_embed` stays off. Putting Grok on the nested-embed list would
break HLS the same way it did on Claude.

---

## CSP — two lists on purpose

`build_widget_meta()` in `widgets.py` ships **different** allowlists under
the two keys. ChatGPT applies both keys but `openai/widgetCSP` wins for its
sandbox; Claude/Cursor read `ui.csp`.

### ChatGPT — `openai/widgetCSP`

- Arrays accept **https origins only**. A scheme-source (`blob:` / `data:`)
  **424s the whole connector** — every tool dies, not just the player
  ([openai-apps-sdk-examples#109](https://github.com/openai/openai-apps-sdk-examples/issues/109)).
  Never put a scheme there.
- `connect_domains` / `resource_domains` list exact Qencode origins: player
  assets (`player-static.qencode.com`, `player.qencode.com`,
  `player-qa.qencode.com`), temporary-output hosts (`cdn.qencode.com`,
  `storage.qencode.com`, `storage-nyc3.qencode.com`), the shared live host
  `stream.qencode.com`, and the four known
  regional S3 endpoints. Public Media Storage CDN is two host wildcards,
  `https://*.media-storage.us-west.qencode.com` and
  `https://*.media-storage.eu-central.qencode.com`. There is no
  `https://*.qencode.com`. The server applies the same allowlist before
  rendering a player. `frame_domains` stays omitted.
- `openai/widgetDomain` **must** be the RS host. Without it ChatGPT has no
  sandbox origin to bind the policy to and applies **none** of
  `openai/widgetCSP`. That is the "CSP off" badge. Never mirror this as
  `ui.domain` — Claude derives that itself and rejects a server-supplied
  value.
- HLS cannot play inside the ChatGPT sandbox. `open_player` still returns a
  result for `.m3u8` / `.mpd` on ChatGPT and Codex, with `client_note` and no
  license key. The host mounts the card anyway; the card shows that sentence
  instead of a player. `frame_domains` and `ui.csp.frameDomains` stay omitted
  because either iframe allowlist aborts the review scan. A blocked analytics
  beacon is not shown: those hosts are absent from `openai/widgetCSP` because
  listing them made ChatGPT drop `player-static`.

### Claude / Cursor — `ui.csp`

- A bare `https://*` or the `https:` scheme-source **poisons the whole
  list**: the host drops every source (including the player bootstrapper)
  and the widget dies with "player script failed to load".
- Omitting CSP entirely also falls back to a restrictive default. We ship the
  same fixed Qencode-origin list plus `blob:`.
- They **block `frame-src`**, so the nested embed is unavailable. In-widget
  MSE is the only HLS path, which is why `blob:` belongs on this list.
- An earlier claim that `blob:` poisons `ui.csp` came from prod while it ran
  `mcp 1.19`, where `_meta` was never sent at all — the list was not
  poisoned, it never arrived. If it ever does poison, the player's status
  line says `policy LACKS player-static`.

### SDK floor

Below `mcp` 1.26 `FunctionResource` has no `meta` field; the SDK drops
`openai/widgetCSP` + `ui.csp` **silently**. MP4 still plays (host default
`media-src https:`); HLS and the nested embed do not — an all-black player
with nothing in any log. `register_player_widget` logs an error at startup.
`pyproject.toml` pins `mcp==2.2.0`. After a deploy, `pip show mcp` on the
host; a long-lived venv that satisfied `mcp>=1.0.0` has sat on 1.19 before.

### Jobs card

Self-contained (inline CSS/JS, no media). It does **not** declare
`openai/widgetCSP` / `ui.csp`. `openai/widgetDomain` is still set so
ChatGPT has a sandbox origin.

### Playback URL gates (`open_player`)

The browser inside the iframe fetches the source, not the RS — no SSRF
surface, but mixed content (http) is rejected, and:

- Manifests (HLS/DASH) must be a **public** URL.
  `_require_self_contained_manifest` rejects presigned ones: the signature
  covers only the playlist, relative segments 403, the player spins forever.
  `get_download_url` always presigns — it is the wrong tool for a manifest.
  For Media Storage, pass `cdn_url` from `list_objects` (omitted on a
  private bucket; do not substitute a presign).
- An unlisted video host returns `client_note` and no license key, and the
  card shows that sentence instead of an empty error shell. Poster URLs
  outside the allowlist are still rejected. Public Media Storage playback is `cdn_url`
  on `*.media-storage.us-west.qencode.com` or
  `*.media-storage.eu-central.qencode.com`. The agent must **not** silently
  repack, transcode, or upload a URL the card cannot play.
- `open_player` remains `openWorldHint: true`: the widget fetches the
  caller-provided URL in the browser, and OpenAI review classifies that
  network interaction as open-world even when the URL is allowlisted.
- Signed-cookie / DRM playback is not supported in the chat sandbox yet.
- Dead links: `open_player` probes a strict-host URL from the RS
  (one byte, 4 s, after the SSRF check). 401/403/404 returns the usual note
  card with `PLAYER_UNAVAILABLE` copy: `presigned` (expired signature, 401
  with no CORS, which only the server can see), `temp` (`storage-*.qencode.com`,
  about 24 h) or `gone`. A probe error or any other status plays as usual.
  If the widget's own probe later sees 401/403/404 after a media error, it
  swaps the player for the same card instead of the red diagnostic bar; the
  raw diagnostic goes to `console.warn`.

`prefer_nested_embed` is decided **on the server** from the host identity
and the source type. The widget must not sniff the client for this: ChatGPT
often omits `window.openai` in the sandbox.

### `/player-embed.html` input checks

The embed is public and unauthenticated, so its hash and `postMessage`
payloads are untrusted. It applies the same rules as `open_player`:

- `source_url` and `poster_url` must be `https` on the strict playback host
  list. `render_player_embed_html` bakes in `STRICT_PLAYBACK_HOSTS` and the
  Media Storage suffixes, so the two lists cannot drift. A foreign source
  shows an error and mounts nothing; a foreign poster is dropped.
- `env` comes from the server (`QENCODE_PLAYER_ENV`); the caller's is ignored.
  `title` is capped at 200 chars, and `source_type` must look like a MIME type.
- `qencode-embed-init` is accepted only from `window.parent`, and only when
  the page is framed. Opened top-level, the hash is the only input.
- The response carries `X-Content-Type-Options: nosniff`.

Only ChatGPT uses the embed, so a change here needs HLS + MP4 retested in
ChatGPT.

---

## Sizing and scrollbars

Hosts size the iframe from `ui/notifications/size-changed`. We send **both**
shapes, in this order:

1. Flat `{width, height}` — the shape Claude reads. Wrapping it in
   `dimensions` first made Claude fall back to a default height and crop
   the video.
2. `{displayMode: "inline", dimensions: {height, width}}` — newer spec.
3. `window.openai.notifyIntrinsicHeight(h)` when it exists (ChatGPT).

`html, body { overflow: hidden }` on both cards. The host sizes from our
report; any overflow inside the document paints a scrollbar around the
card, a vertical bar eats width, and that triggers a horizontal one.

### Jobs card specifics

- Report the **card** bounding-box height, not `document.scrollHeight`
  (which latches high if html/body grow with the iframe).
- Write that height onto `html`/`body` **without** the Cursor pad. The pad
  is added only to the number we report, and only when `isCursorHost()`.
  Grok honors the report to the pixel; writing the pad onto the document
  (or reporting it there) overflows Grok.
- `#qj-list` has no `max-height` / `overflow` until the rows actually
  exceed 520 px (`qj-can-scroll`). A box with `max-height` + `overflow`
  reserves a gutter on hosts with non-overlay scrollbars even when there
  is nothing to scroll.
- Observe the **card** with `ResizeObserver`, not `documentElement` — that
  observer was part of the latch.

### Player specifics

- Status line is **in flow** above the video, never `position: absolute`.
  As an overlay it was missing from the reported height, so the host sized
  the iframe without it and clipped the picture.
- Sum visible children as well as `scrollHeight`: with `overflow: hidden`,
  a clipped document can report a height no larger than the box it was
  already squeezed into, which latches the player short.
- A note-only card (no license key, `client_note` set) reports the status
  line only. `scrollHeight` there equals the host's default player iframe
  and latches a black 16:9 under the sentence. The host still mounts the
  tool's output template; the card cannot be omitted.

### A scrollbar on both cards

Host-side. Do not start another CSS/height round. The jobs-widget v17–v20
cycle (overflow on the list → drop the 8 px pad globally → Cursor-only pad
→ defer the list scrollport) all failed for this reason: the bar lived one
frame up. See Grok below.

Windows *Settings → Accessibility → Visual effects → "Always show
scrollbars"* makes Chromium paint **non-overlay** bars that take layout
space. Overlay bars (the default) hide the same overflow. Gutenberg's
device-preview scrollbar fix uses the same test advice
([WordPress/gutenberg#66494](https://github.com/WordPress/gutenberg/pull/66494)).
If a report comes from macOS or from overlay-scrollbar Windows, the bar
may be absent even when the bug is present.

---

## Grok sandbox proxy (QCD-4790)

Grok wraps every MCP App in a double iframe. The inner guest is our HTML;
the outer page is a static proxy at
`https://mcp-sandbox.grokusercontent.com/` (public — `GET` it). Its source
is:

```css
html, body { margin: 0; padding: 0; width: 100%; height: 100%; }
iframe { width: 100%; height: 100%; border: none; } /* no display: block */
```

```js
const inner = document.createElement('iframe');
inner.src = 'about:blank';
document.body.appendChild(inner);
// on sandbox-resource-ready: inner.contentDocument.write(html)
```

Two consequences:

1. **The inner iframe stays `display: inline`.** An inline replaced element
   sits on a line box and keeps baseline descender space under it. The
   proxy document is therefore a few px taller than the viewport Grok
   sized from our `size-changed` report → the **proxy's** scrollbar, plus a
   strip of the proxy's canvas under the card. The proxy declares no
   `background` and no `color-scheme`, so that strip is white even in dark
   theme. The gap is a **constant**; reporting a smaller height shrinks
   viewport and frame together and changes nothing.
2. **No `sandbox` attribute** on that inner iframe, and it is created as
   `about:blank` + `document.write`, so the guest **inherits the proxy
   origin**. `window.frameElement` is reachable.

Measured with a temporary ruler in the jobs card (`JOBS_WIDGET_VERSION`
v21, since removed): `reported height == window.innerHeight ==
documentElement.clientHeight` (238 in the sample). Grok honors the report
to the pixel. The 50 px colour ruler at the bottom of the card was fully
visible, so the host hides none of *our* pixels — the overflow is the
proxy's descender gap, not our layout.

### What we do about it

Both widgets call `unwedgeHostFrame()`: if `window.frameElement` exists and
its computed `display` still starts with `inline`, set `display: block` —
the one line the proxy omits.

Guarded twice:

- `frameElement` is `null` wherever the host isolates the frame (ChatGPT,
  Claude). The function is a no-op there, including on Cursor.
- The computed style must start with `inline`, so hosts that already
  block-level the frame are untouched.

Keep the two copies identical (a unit test compares them modulo
whitespace). Our own nested `/player-embed.html` iframe already had
`display:block` in its inline style — we were not reproducing the trap
inside the player.

This is a guest patching host DOM. It is the line the proxy's own CSS
implies (`width/height: 100%; border: none`) and it self-disables without
same-origin access. Upstream is still worth filing: `ext-apps` has **zero**
scrollbar issues as of this writing; the bar is only obvious on Windows
with non-overlay scrollbars, which is likely why it went unreported.
Grok's host is known-buggy in general ([ext-apps#750](https://github.com/modelcontextprotocol/ext-apps/issues/750)).

In-iframe signature, from the v21 strip:

```
anc=https://mcp-sandbox.grokusercontent.com,https://grok.com
ref=https://mcp-sandbox.grokusercontent.com/
cur=0
```

`isCursorHost()` correctly stays false there, so the 8 px Cursor pad does
not leak into Grok.

---

## Cache keys

ChatGPT caches `tools/list` and `ui://` HTML hard. Stale cache = missing
tools, `Failed to fetch template`, or yesterday's HLS/CSP/scrollbar bug.

| Constant | File | Bump when |
| -------- | ---- | --------- |
| `WIDGET_VERSION` | `widgets.py` | player HTML, its CSP/`_meta`, or `/player-embed.html` |
| `JOBS_WIDGET_VERSION` | `jobs_widget.py` | jobs HTML or its `_meta` — **not** when the player changes |

Bump the constant **in the same change**. Nothing busts the cache on its
own. After QA deploy: connector **Refresh**, then a **new chat**.

A per-deploy id (Unix timestamp) was tried and removed: it changed the URI
and every tool title on each restart, which showed up as version noise in
the client's tool-permission list. Restarts vastly outnumber widget
changes.

URI templates (`ui://widget/qencode-player-{version}.html` and the jobs
equivalent) serve current HTML for any older id, including the
timestamp-based and v4–v10-era names already cached by live sessions. Do
**not** advertise those as direct resources: it duplicates widget metadata in
`resources/list`. Only the unversioned pre-template player URI remains a
direct legacy resource.

If tool titles or descriptions change, regenerate
`tests/protocol/tools_list.snapshot.json` and the description hashes
(`scripts/regen_tools_snapshot.py`).

---

## Handshake and host-specific traps

- Send `ui/initialize` and then `ui/notifications/initialized`. Claude
  keeps the iframe reserved-but-hidden until `initialized`; waiting for a
  specific `initialize` **response** shape deadlocks
  ([ext-apps#671](https://github.com/modelcontextprotocol/ext-apps/issues/671),
  recipe in [primevalsoup/mcp-apps-claude-demo](https://github.com/primevalsoup/mcp-apps-claude-demo)).
  ChatGPT skips this handshake (`window.openai` bridge) and still renders.
- `autoResize: true` (SDK default) plus `height: 100vh` is an infinite
  growth loop ([ext-apps#502](https://github.com/modelcontextprotocol/ext-apps/issues/502)).
  We do not use the JS SDK; we report a measured content height ourselves.
  Do not put `100vh` / `height: 100%` on `html`/`body`.
- Cursor collapses the tool-call block. `open_player` / `list_jobs` return
  `client_note` when `_client_identity()` matches `cursor`; `SERVER_INSTRUCTIONS`
  tells the agent to pass that on. Nothing in the spec lets a widget expand
  its own container.

---

## Debugging

There is no `get_mcp_build` tool. The widgets report their own state.

**Player status line** (visible by default) names the widget version and
the failure: blocked CSP directive, media error, HTTP status of the source,
whether MSE was attached. "Media error 4" is ambiguous alone — the line
also says whether a `blob:` URL was handed to `<video>` and what the source
returned. A `403` there is usually Qencode's 24-hour temp storage expiring,
not a player bug. `policy LACKS player-static` means the strict CSP never
arrived or was poisoned.

**Jobs card.** Loader stays up until `refresh_jobs` returns. If Cursor
flashes `downloading` then `completed`, the boot-refresh path regressed.

**Checklist before blaming CSS**

1. `pip show mcp` on the host — needs 1.26+ (`2.2.0` pinned).
2. Connector Refresh → **new chat** (not the same thread).
3. Does the **other** widget show the same chrome? → host, not us.
4. HLS vs MP4, ChatGPT vs Claude — opposite CSP. Test both.
5. Presigned `.m3u8` / `.mpd` → reject, don't "fix" with a transcode.

---

## Code map

| Piece | Where |
| ----- | ----- |
| Player HTML, CSP `_meta`, nested embed, SDK-floor check | `src/qencode_mcp/server/widgets.py` |
| Jobs HTML, Cursor pad, `unwedgeHostFrame`, list scrollport | `src/qencode_mcp/server/jobs_widget.py` |
| Host identity, CSP/embed gates, `client_note`, URL validation | `src/qencode_mcp/server/tools.py` (`_client_identity` and neighbours) |
| Nested embed HTTP route | `src/qencode_mcp/server/app.py` (`PLAYER_EMBED_PATH`) |
| Agent-facing `open_player` / `list_jobs` rules | `src/qencode_mcp/server/instructions.py` |
| Operational "bump the version" checklist | `.cursor/rules/player-widget-cache.mdc` |
| Tests pinning HTML contracts | `tests/unit/test_jobs_widget.py`, `tests/unit/test_player_host_allowlist.py`, `tests/protocol/test_jobs_widget.py`, `tests/protocol/test_player_embed.py` |
