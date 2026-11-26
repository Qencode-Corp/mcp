"""Inline MCP Apps UI widget: compact transcoding-jobs card.

Host-by-host sizing, the Cursor height pad, and the Grok proxy scrollbar
(``unwedgeHostFrame``) are documented in ``docs/mcp-widgets.md``. A sibling
of the player widget (``widgets.py``). ``list_jobs`` advertises
``_meta.ui.resourceUri`` (and the ChatGPT ``openai/outputTemplate`` alias)
pointing at the ``ui://`` resource registered here. The host pipes the tool's
structured result into the iframe; this page reads it and renders the list.

No Qencode credentials reach the widget — only the already-public job ids,
status strings, and https output URLs from ``/v1/status``. Error/warning text
is untrusted data: it is HTML-escaped before insert, and ``<qencode_untrusted>``
wrappers (added for the agent) are stripped so they never show in the card.

Cache key: ``JOBS_WIDGET_VERSION`` is a hand-bumped literal, same rationale as
``WIDGET_VERSION`` on the player — ChatGPT caches ``tools/list`` + ``ui://``
HTML, and a per-deploy id leaked into the client's tool-permission list.

ChatGPT remounts this iframe when ``callTool("list_jobs")`` hits the
same ``outputTemplate`` and then rebinds ``toolOutput`` to the *first*
snapshot (often ``queued`` / 0%). The card therefore polls
``refresh_jobs`` (no widget template) and ignores later host replays of
that first ``list_jobs`` result. On mount the card keeps the loader up
and paints only after ``refresh_jobs`` returns — otherwise Cursor shows
the cached first snapshot (``downloading``) for a couple of seconds and
then flips to ``completed``. ``completed`` / ``error`` also cannot walk
back to an in-flight badge; the last good rows are persisted in
``window.openai.widgetState``.
"""

from __future__ import annotations

import json
import logging

from mcp.server.mcpserver import MCPServer

from .widgets import (
    PLAYER_WIDGET_MIME,
    _AppUIResource,
    _patch_template_function_resource,
    resource_host,
    widget_csp_meta_supported,
)

logger = logging.getLogger(__name__)

# Independent of the player cache key — bump this when the jobs HTML or its
# CSP ``_meta`` changes, not when the player changes.
JOBS_WIDGET_VERSION = "v24"
JOBS_WIDGET_URI = f"ui://widget/qencode-jobs-{JOBS_WIDGET_VERSION}.html"
JOBS_WIDGET_URI_TEMPLATE = "ui://widget/qencode-jobs-{version}.html"


def build_jobs_widget_meta() -> dict:
    """CSP ``_meta`` for the jobs card.

    The card is self-contained (inline CSS/JS, no media, no third-party
    scripts), so it does not declare ``openai/widgetCSP`` / ``ui.csp``
    allowlists. ``openai/widgetDomain`` is still set: ChatGPT uses it as the
    sandbox origin. Do NOT mirror it as ``ui.domain`` — Claude rejects a
    server-supplied value.
    """
    return {"openai/widgetDomain": resource_host()}


_JOBS_WIDGET_TEMPLATE = """<!doctype html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  :root {
    color-scheme: light dark;
    --color-background-primary: light-dark(#ffffff, #1c1c1e);
    --color-background-secondary: light-dark(#f5f5f7, #2c2c2e);
    --color-background-tertiary: light-dark(#ececee, #3a3a3c);
    --color-text-primary: light-dark(#1d1d1f, #f5f5f7);
    --color-text-secondary: light-dark(#6e6e73, #a1a1a6);
    --color-text-tertiary: light-dark(#8e8e93, #8e8e93);
    --color-text-info: light-dark(#0071e3, #0a84ff);
    --color-text-success: light-dark(#248a3d, #32d74b);
    --color-text-danger: light-dark(#d70015, #ff453a);
    --color-text-warning: light-dark(#c93400, #ff9f0a);
    --color-background-success: light-dark(#e4f8e9, #1c3d24);
    --color-background-danger: light-dark(#fde8ea, #3d1c1c);
    --color-background-warning: light-dark(#fff4e5, #3d2e14);
    --color-background-info: light-dark(#e6f1fb, #1c2e3d);
    --color-border-primary: light-dark(#d2d2d7, #48484a);
    --color-border-secondary: light-dark(#e5e5ea, #3a3a3c);
    --font-sans: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
    --font-mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    --border-radius-sm: 8px;
    --border-radius-md: 12px;
    --border-radius-full: 999px;
    --surface-2: var(--color-background-primary);
    --surface-1: var(--color-background-secondary);
    --border: var(--color-border-secondary);
    --border-stronger: var(--color-border-primary);
    --text-muted: var(--color-text-tertiary);
    --text-secondary: var(--color-text-secondary);
    --text-accent: var(--color-text-info);
    --text-success: var(--color-text-success);
    --text-danger: var(--color-text-danger);
    --text-warning: var(--color-text-warning);
    --bg-success: var(--color-background-success);
    --bg-danger: var(--color-background-danger);
    --bg-warning: var(--color-background-warning);
    --bg-accent: var(--color-background-info);
    --radius: var(--border-radius-sm);
  }
  /* Cursor sizes the iframe from our reported height. If html/body can
     scroll or grow with the iframe, scrollHeight latches high: a second
     (outer) scrollbar, a tall empty hole, and chat text showing through.
     Hide the document scrollbar even if the host lands 1px short — the
     list keeps its own overflow.

     Grok's scrollbar is NOT this: it belongs to their sandbox proxy
     document, one frame up, and no height we report can cancel it. See
     unwedgeHostFrame below and .cursor/rules/player-widget-cache.mdc
     before touching heights again. */
  html, body {
    margin: 0; padding: 0; overflow: hidden !important; height: auto;
    max-height: 100%;
    background: var(--color-background-primary);
    color: var(--color-text-primary); font-family: var(--font-sans);
    scrollbar-width: none !important;
  }
  html::-webkit-scrollbar, body::-webkit-scrollbar,
  .qj-card::-webkit-scrollbar {
    width: 0 !important; height: 0 !important; display: none !important;
  }
  body { min-height: 48px; }
  button { font-family: inherit; color: inherit; }
  .qj-card {
    background: var(--surface-2);
    border: 0.5px solid var(--border);
    border-radius: var(--border-radius-md);
    overflow: clip;
    max-width: 100%;
  }
  /* No scrollport until the rows actually exceed 520px: a box with
     max-height + overflow reserves a gutter on hosts with non-overlay
     scrollbars, and a one-row card has nothing to scroll. */
  #qj-list { overflow: visible; }
  #qj-list.qj-can-scroll {
    max-height: 520px;
    overflow-x: hidden;
    overflow-y: auto;
  }
  #qj-list > :last-child { border-bottom: none; }
  @keyframes qjspin { to { transform: rotate(360deg); } }
  .qj-spin { animation: qjspin 1s linear infinite; display: inline-block; }
  .qj-ico { width: 14px; height: 14px; display: inline-block; vertical-align: -2px; flex-shrink: 0; pointer-events: none; }
  .qj-kind { width: 18px; height: 18px; display: inline-block; flex-shrink: 0; pointer-events: none; }
  .qj-refresh {
    display: inline-flex; align-items: center; gap: 5px;
    font-size: 12px; padding: 4px 10px; height: auto;
    border-radius: 999px; border: 0.5px solid var(--border);
    background: transparent; cursor: pointer; color: var(--text-secondary);
  }
  .qj-refresh:disabled { opacity: 0.55; cursor: default; }
  .qj-refresh[hidden] { display: none !important; }
  .qj-live {
    display: inline-flex; align-items: center; gap: 6px;
    font-size: 12px; font-weight: 500; padding: 4px 10px; height: auto;
    border-radius: 999px; border: 0.5px solid var(--border);
    background: transparent; color: var(--text-secondary);
    white-space: nowrap;
  }
  .qj-live[hidden] { display: none !important; }
  .qj-live-dot {
    width: 7px; height: 7px; border-radius: 50%;
    background: var(--text-danger);
    flex-shrink: 0;
  }
  .qj-portal {
    display: inline-flex; align-items: center; gap: 4px;
    font-size: 11px; font-weight: 500; padding: 3px 8px; height: auto;
    border-radius: 999px; border: 0.5px solid var(--border);
    background: transparent; cursor: pointer; color: var(--text-secondary);
    text-decoration: none; white-space: nowrap; flex-shrink: 0;
  }
</style>
</head>
<body>
<h2 class="sr-only" style="position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)">Compact list of transcoding jobs with clickable job IDs, inline error details, and output URLs for completed jobs</h2>
<div class="qj-card">
  <div style="display:flex;align-items:center;justify-content:space-between;padding:12px 16px;border-bottom:0.5px solid var(--border);flex-wrap:wrap;gap:8px;">
    <div>
      <p style="margin:0;font-size:14px;font-weight:500;">Transcoding jobs</p>
      <p style="margin:0;font-size:12px;color:var(--text-muted);" id="qj-summary">Loading…</p>
    </div>
    <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
      <span id="qj-live" class="qj-live" hidden aria-live="polite" title="Statuses update automatically while jobs are in progress">
        <span class="qj-live-dot" aria-hidden="true"></span>Live
      </span>
      <button type="button" class="qj-refresh" id="qj-refresh" data-refresh aria-label="Refresh job statuses">
        <span data-refresh-icon></span>Refresh
      </button>
      <div style="display:flex;gap:6px;" id="qj-filters"></div>
    </div>
  </div>
  <div id="qj-list">
    <p style="padding:24px 16px;margin:0;font-size:13px;color:var(--text-muted);text-align:center;">Loading jobs…</p>
  </div>
</div>
<script>
(function () {
  var WIDGET_VERSION = __WIDGET_VERSION_JSON__;
  var JOBS = [];
  var loaded = false;
  var LAST_TOKENS = [];
  var persistKey = "";
  var hostOutputLocked = false;
  var REFRESH_TOOL = "refresh_jobs";
  var filter = "all", open = null, nextId = 1, initId = null;
  var refreshCallId = null, refreshing = false, refreshTimer = null, refreshMode = null;
  var autoTimer = null, autoTicks = 0, autoFails = 0;
  var AUTO_MS = 5000, AUTO_MAX = 720, AUTO_FAILS = 3;
  var FILTERS = [["all","All"],["active","Active"],["completed","Done"],["error","Errors"]];
  var ACTIVE = ["downloading","queued","encoding","saving"];
  var TERMINAL = ["completed","error"];
  var STATUS = {
    completed:  {label:"Completed",   bg:"var(--bg-success)", fg:"var(--text-success)", spin:false, icon:"check"},
    error:      {label:"Error",       bg:"var(--bg-danger)",  fg:"var(--text-danger)",  spin:false, icon:"alert"},
    downloading:{label:"Downloading", bg:"var(--bg-accent)",  fg:"var(--text-accent)",  spin:false, icon:"down"},
    queued:     {label:"Queued",      bg:"var(--bg-warning)", fg:"var(--text-warning)", spin:false, icon:"clock"},
    encoding:   {label:"Encoding",    bg:"var(--bg-accent)",  fg:"var(--text-accent)",  spin:true,  icon:"loader"},
    saving:     {label:"Saving",      bg:"var(--bg-success)", fg:"var(--text-success)", spin:false, icon:"folder"}
  };
  var ICONS = {
    check: '<svg class="qj-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z"/><path d="m9 12 2 2 4-4"/></svg>',
    alert: '<svg class="qj-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 8v4M12 16h.01"/></svg>',
    down: '<svg class="qj-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 8v8M8 12l4 4 4-4"/></svg>',
    clock: '<svg class="qj-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>',
    loader: '<svg class="qj-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M12 3a9 9 0 1 0 9 9"/></svg>',
    folder: '<svg class="qj-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M3 7h6l2 2h10v10H3z"/></svg>',
    copy: '<svg class="qj-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V5h10"/></svg>',
    copied: '<svg class="qj-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="m5 12 5 5L20 7"/></svg>',
    chevronDown: '<svg class="qj-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>',
    chevronUp: '<svg class="qj-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="m18 15-6-6-6 6"/></svg>',
    external: '<svg class="qj-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M14 5h5v5M19 5 10 14"/><path d="M19 13v5a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1h5"/></svg>',
    warn: '<svg class="qj-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="m12 3 10 18H2L12 3z"/><path d="M12 10v4M12 18h.01"/></svg>',
    refresh: '<svg class="qj-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M21 12a9 9 0 1 1-2.6-6.35"/><path d="M21 3v6h-6"/></svg>',
    portal: '<svg class="qj-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18M9 4v5"/></svg>'
  };
  var KIND_ICONS = {
    Video: '<svg class="qj-kind" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><rect x="3" y="6" width="18" height="12" rx="2"/><path d="m10 9 6 3-6 3z" fill="currentColor" stroke="none"/></svg>',
    Audio: '<svg class="qj-kind" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M4 10v4h4l5 4V6L8 10H4z"/><path d="M16 9.5a3.5 3.5 0 0 1 0 5"/><path d="M18.5 7a7 7 0 0 1 0 10"/></svg>',
    Image: '<svg class="qj-kind" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="8.5" cy="10" r="1.5"/><path d="m21 15-5-5-8 8"/></svg>',
    Text: '<svg class="qj-kind" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M6 3h8l6 6v12H6z"/><path d="M14 3v6h6M9 13h8M9 17h5"/></svg>',
    Mixed: '<svg class="qj-kind" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><rect x="8" y="8" width="13" height="13" rx="2"/><path d="M4 16V6a2 2 0 0 1 2-2h10"/></svg>'
  };
  (function () {
    var el = document.querySelector("#qj-refresh [data-refresh-icon]");
    if (el) el.innerHTML = ICONS.refresh;
  })();

  function sendRequest(method, params) {
    var id = nextId++;
    try { parent.postMessage({ jsonrpc: "2.0", id: id, method: method, params: params || {} }, "*"); } catch (e) {}
    return id;
  }
  function sendNotification(method, params) {
    try { parent.postMessage({ jsonrpc: "2.0", method: method, params: params || {} }, "*"); } catch (e) {}
  }
  var lastReportH = 0, lastReportW = 0, sizeTimer = null;
  /* Cursor's iframe UA still has ``Cursor/`` (Electron). Grok / ChatGPT /
     Claude do not. Pad the *report* only for Cursor — their shrink
     animation lands 1–2px short and draws an outer bar. Never write the
     pad onto html/body: Grok honors the report and would overflow. */
  var SIZE_PAD = 8;
  function isCursorHost() {
    var blob = "";
    try { blob += navigator.userAgent || ""; } catch (e) {}
    try { blob += " " + (document.referrer || ""); } catch (e) {}
    try {
      var origins = location.ancestorOrigins;
      if (origins) {
        for (var i = 0; i < origins.length; i++) blob += " " + origins[i];
      }
    } catch (e) {}
    blob = blob.toLowerCase();
    return blob.indexOf("cursor/") >= 0
      || blob.indexOf("cursor.com") >= 0
      || blob.indexOf("vscode-webview") >= 0;
  }
  function reportSize() {
    if (sizeTimer != null) return;
    sizeTimer = window.setTimeout(flushSize, 16);
  }
  /* Grok's sandbox proxy (mcp-sandbox.grokusercontent.com) sizes the frame it
     puts us in with `width/height: 100%` but never `display: block`, so the
     inline replaced element keeps baseline descender space under it. The proxy
     document is then a few px taller than the viewport the host sized from our
     reported height: a permanent scrollbar plus a strip of the proxy's white
     canvas under the card, on every MCP app there, ours and the player alike.
     The gap does not scale with height, so reporting less cannot cancel it —
     don't try again. The proxy builds our frame as `about:blank` +
     document.write with no sandbox attribute, so we inherit its origin and can
     supply the missing line. `frameElement` is null wherever the host isolates
     the frame properly, and the computed-style guard makes this a no-op on
     hosts that already block-level it. */
  var hostFrameFixed = false;
  function unwedgeHostFrame() {
    if (hostFrameFixed) return;
    try {
      var el = window.frameElement;
      if (!el || !el.ownerDocument || !el.ownerDocument.defaultView) return;
      var display = el.ownerDocument.defaultView.getComputedStyle(el).display;
      if (display && display.indexOf("inline") === 0) {
        el.style.display = "block";
        hostFrameFixed = true;
      }
    } catch (e) {}
  }
  function flushSize() {
    sizeTimer = null;
    unwedgeHostFrame();
    var card = document.querySelector(".qj-card");
    var contentH = card ? Math.round(card.getBoundingClientRect().height) : 48;
    contentH = Math.max(contentH, 48);
    var h = contentH + (isCursorHost() ? SIZE_PAD : 0);
    var w = document.documentElement ? document.documentElement.clientWidth : 0;
    if (document.documentElement) {
      document.documentElement.style.height = contentH + "px";
      document.documentElement.style.overflow = "hidden";
    }
    if (document.body) {
      document.body.style.height = contentH + "px";
      document.body.style.overflow = "hidden";
    }
    if (h === lastReportH && w === lastReportW) return;
    lastReportH = h;
    lastReportW = w;
    if (h > 0) sendNotification("ui/notifications/size-changed", { width: w, height: h });
    sendNotification("ui/notifications/size-changed", {
      displayMode: "inline",
      dimensions: { height: h, width: Math.max(w, 320) }
    });
    try {
      if (window.openai && typeof window.openai.notifyIntrinsicHeight === "function") {
        window.openai.notifyIntrinsicHeight(h);
      }
    } catch (e) {}
  }
  function sendPrompt(text) {
    try {
      if (window.openai && typeof window.openai.sendFollowUpMessage === "function") {
        window.openai.sendFollowUpMessage({ prompt: text });
        return;
      }
    } catch (e) {}
    sendRequest("ui/message", { role: "user", content: { type: "text", text: text } });
  }
  function openLink(url) {
    try {
      if (window.openai && typeof window.openai.openExternal === "function") {
        window.openai.openExternal({ href: url });
        return;
      }
    } catch (e) {}
    sendRequest("ui/open-link", { url: url });
  }
  function unwrap(s) {
    return String(s || "").replace(/<\\/?qencode_untrusted>/gi, "");
  }
  function escapeHtml(s) {
    return String(s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }
  function text(s) { return escapeHtml(unwrap(s)); }

  function copyFallback(value) {
    var ta = document.createElement("textarea");
    ta.value = value;
    ta.setAttribute("readonly", "");
    ta.style.cssText = "position:fixed;left:-9999px;top:0";
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    var ok = false;
    try { ok = document.execCommand("copy"); } catch (err) {}
    document.body.removeChild(ta);
    return ok;
  }
  function markCopied(from) {
    var row = from && from.closest ? from.closest("[data-row]") : null;
    var iconBtn = (row && row.querySelector("[data-copy-icon]")) || from;
    if (!iconBtn) return;
    iconBtn.innerHTML = ICONS.copied;
    window.setTimeout(function () { iconBtn.innerHTML = ICONS.copy; }, 1200);
  }
  function copyJobId(value, from) {
    if (!value) return;
    // execCommand must run in the same user-gesture turn. Clipboard API is
    // async and, in the sandbox iframe, usually fails *after* the gesture
    // has expired — so the fallback would also fail if we tried it first.
    if (copyFallback(value)) {
      markCopied(from);
      return;
    }
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        navigator.clipboard.writeText(value).then(function () { markCopied(from); }).catch(function () {});
      }
    } catch (err) {}
  }

  function applyHostContext(hc) {
    if (!hc) return;
    var vars = hc.styles && hc.styles.variables;
    if (vars) {
      var root = document.documentElement;
      Object.keys(vars).forEach(function (k) {
        if (typeof vars[k] === "string") root.style.setProperty(k, vars[k]);
      });
    }
    if (hc.theme === "dark" || hc.theme === "light") {
      document.documentElement.style.colorScheme = hc.theme;
    }
  }

  function badge(s) {
    var c = STATUS[s] || STATUS.queued;
    var spin = c.spin ? " qj-spin" : "";
    var icon = ICONS[c.icon] || "";
    return '<span style="display:inline-flex;align-items:center;gap:5px;font-size:12px;font-weight:500;padding:3px 9px;border-radius:999px;background:' +
      c.bg + ";color:" + c.fg + ';white-space:nowrap;"><span class="' + spin.trim() + '">' + icon + "</span>" + c.label + "</span>";
  }

  function metaLine(j) {
    var bits = [j.project, j.fmt, j.size].filter(function (x) { return unwrap(x); });
    if (j.percent != null && ACTIVE.indexOf(j.status) >= 0) bits.push(Math.round(Number(j.percent)) + "%");
    return bits.map(text).join(" · ");
  }

  function outputTile(j) {
    var kind = unwrap(j.kind);
    if (!kind) return "";
    var icon = KIND_ICONS[kind] || "";
    var detail = unwrap(j.fmt);
    var sub = (detail && detail !== kind)
      ? '<p style="margin:2px 0 0;font-size:11px;color:var(--text-muted);line-height:1.3;">' + text(detail) + "</p>"
      : "";
    return '<div style="background:var(--surface-1);border-radius:var(--radius);padding:8px 10px;">' +
      '<p style="margin:0;font-size:11px;color:var(--text-muted);">Output</p>' +
      '<p style="margin:2px 0 0;font-size:14px;font-weight:500;display:flex;align-items:center;gap:6px;">' +
      '<span style="display:inline-flex;color:var(--text-accent);">' + icon + "</span>" +
      text(kind) + "</p>" + sub + "</div>";
  }

  function portalButton(j) {
    var url = unwrap(j.portal_url);
    if (!url) return "";
    return '<a class="qj-portal" href="' + escapeHtml(url) + '" data-openurl="' + escapeHtml(url) + '" data-portal aria-label="View in Qencode portal" title="View in portal">' +
      ICONS.portal + "View in portal</a>";
  }

  function detail(j) {
    var tiles = outputTile(j) + [["Source length", j.len], ["Total size", j.size], ["Expires", j.expire]]
      .filter(function (pair) { return unwrap(pair[1]); })
      .map(function (pair) {
        return '<div style="background:var(--surface-1);border-radius:var(--radius);padding:8px 10px;"><p style="margin:0;font-size:11px;color:var(--text-muted);">' +
          text(pair[0]) + '</p><p style="margin:2px 0 0;font-size:13px;">' + text(pair[1]) + "</p></div>";
      }).join("");
    var extra = "";
    if (j.status === "error") {
      if (unwrap(j.error)) {
        extra += '<div style="grid-column:1/-1;background:var(--bg-danger);border-radius:var(--radius);padding:10px 12px;">' +
          '<p style="margin:0;font-size:12px;font-weight:500;color:var(--text-danger);">' + ICONS.alert + " Error</p>" +
          '<p style="margin:3px 0 0;font-size:13px;color:var(--text-danger);">' + text(j.error) + "</p></div>";
      }
      if (unwrap(j.warning)) {
        extra += '<div style="grid-column:1/-1;background:var(--bg-warning);border-radius:var(--radius);padding:10px 12px;">' +
          '<p style="margin:0;font-size:12px;font-weight:500;color:var(--text-warning);">' + ICONS.warn + " Warning</p>" +
          '<p style="margin:3px 0 0;font-size:13px;color:var(--text-warning);">' + text(j.warning) + "</p></div>";
      }
    }
    if (j.status === "completed" && j.outputs && j.outputs.length) {
      extra += j.outputs.map(function (o, i) {
        var url = unwrap(o.url);
        var shown = url.replace(/^https:\\/\\//, "");
        var portal = i === 0 ? portalButton(j) : "";
        var outSize = unwrap(o.size);
        var sizeBit = outSize
          ? '<span style="font-size:11px;color:var(--text-muted);white-space:nowrap;">' + text(outSize) + "</span>"
          : "";
        return '<div style="grid-column:1/-1;display:flex;align-items:center;gap:10px;background:var(--surface-1);border-radius:var(--radius);padding:9px 12px;">' +
          '<span style="font-size:12px;font-weight:500;background:var(--bg-success);color:var(--text-success);padding:2px 8px;border-radius:999px;white-space:nowrap;">' +
          text(o.format) + "</span>" +
          '<a href="' + escapeHtml(url) + '" data-openurl="' + escapeHtml(url) + '" style="font-size:12px;font-family:var(--font-mono);color:var(--text-accent);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1;text-decoration:none;">' +
          text(shown) + "</a>" + sizeBit +
          '<a href="' + escapeHtml(url) + '" data-openurl="' + escapeHtml(url) + '" aria-label="Open output URL" title="Open output URL" style="display:inline-flex;align-items:center;color:var(--text-muted);flex-shrink:0;text-decoration:none;">' +
          ICONS.external + "</a>" + portal + "</div>";
      }).join("");
    } else if (unwrap(j.portal_url)) {
      extra += '<div style="grid-column:1/-1;display:flex;justify-content:flex-end;">' + portalButton(j) + "</div>";
    }
    if (!tiles && !extra) return "";
    return '<div style="padding:0 16px 12px;display:grid;grid-template-columns:repeat(auto-fit,minmax(110px,1fr));gap:8px;">' + tiles + extra + "</div>";
  }

  function render() {
    var list = document.getElementById("qj-list");
    if (!loaded) {
      document.getElementById("qj-summary").textContent = "Loading…";
      list.innerHTML = '<p style="padding:24px 16px;margin:0;font-size:13px;color:var(--text-muted);text-align:center;">Loading jobs…</p>';
      syncLiveBadge();
      syncListScroll();
      reportSize();
      return;
    }
    var rows = JOBS.filter(function (j) {
      return filter === "all" || (filter === "active" ? ACTIVE.indexOf(j.status) >= 0 : j.status === filter);
    });
    var errors = JOBS.filter(function (j) { return j.status === "error"; }).length;
    document.getElementById("qj-summary").textContent = JOBS.length + " jobs · " + errors + " errors";
    if (!rows.length) {
      var empty = JOBS.length ? "No jobs match this filter." : "No jobs to show.";
      list.innerHTML = '<p style="padding:24px 16px;margin:0;font-size:13px;color:var(--text-muted);text-align:center;">' + empty + "</p>";
      syncLiveBadge();
      syncListScroll();
      reportSize();
      return;
    }
    list.innerHTML = rows.map(function (j) {
      var exp = open === j.id;
      var idShown = unwrap(j.id);
      var shortId = idShown.length > 12 ? idShown.slice(0, 12) + "…" : idShown;
      return '<div style="border-bottom:0.5px solid var(--border);">' +
        '<div data-row="' + escapeHtml(j.id) + '" style="display:flex;align-items:center;gap:10px;padding:10px 16px;cursor:pointer;">' +
        '<div style="flex:1;min-width:0;">' +
        '<div style="display:flex;align-items:center;gap:6px;">' +
        '<button type="button" data-copy="' + escapeHtml(j.id) + '" aria-label="Copy job ID ' + escapeHtml(idShown) + '" style="border:none;background:none;padding:0;height:auto;font-family:var(--font-mono);font-size:13px;color:var(--text-accent);text-decoration:underline;text-underline-offset:2px;cursor:pointer;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:130px;">' +
        text(shortId) + "</button>" +
        '<button type="button" data-copy="' + escapeHtml(j.id) + '" data-copy-icon aria-label="Copy job ID" style="border:none;background:none;padding:2px;height:auto;color:var(--text-muted);cursor:pointer;">' +
        ICONS.copy + "</button></div>" +
        '<p style="margin:2px 0 0;font-size:12px;color:var(--text-secondary);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' +
        metaLine(j) + "</p></div>" +
        badge(j.status) +
        (exp ? ICONS.chevronUp : ICONS.chevronDown) +
        "</div>" + (exp ? detail(j) : "") + "</div>";
    }).join("");
    syncLiveBadge();
    syncListScroll();
    reportSize();
  }

  function syncListScroll() {
    var list = document.getElementById("qj-list");
    if (!list) return;
    list.classList.remove("qj-can-scroll");
    if (list.scrollHeight > 520) list.classList.add("qj-can-scroll");
  }

  function renderFilters() {
    document.getElementById("qj-filters").innerHTML = FILTERS.map(function (pair) {
      var on = filter === pair[0];
      return '<button data-filter="' + pair[0] + '" style="font-size:12px;padding:4px 10px;height:auto;border-radius:999px;border:0.5px solid ' +
        (on ? "var(--border-stronger)" : "var(--border)") + ";background:" + (on ? "var(--surface-1)" : "transparent") +
        ";font-weight:" + (on ? "500" : "400") + ';cursor:pointer;">' + pair[1] + "</button>";
    }).join("");
  }

  function extractOutput(params) {
    if (!params) return null;
    if (params.structuredContent && Array.isArray(params.structuredContent.jobs)) return params.structuredContent;
    if (params.result && params.result.structuredContent && Array.isArray(params.result.structuredContent.jobs)) {
      return params.result.structuredContent;
    }
    if (params.jobs && Array.isArray(params.jobs)) return params;
    if (params.content && params.content.length) {
      for (var i = 0; i < params.content.length; i++) {
        var c = params.content[i];
        if (c && c.type === "text" && c.text) {
          try {
            var parsed = JSON.parse(c.text);
            if (parsed && Array.isArray(parsed.jobs)) return parsed;
          } catch (e) {}
        }
      }
    }
    return null;
  }
  function rememberTokens(tokens) {
    if (!Array.isArray(tokens) || !tokens.length) return;
    var next = [];
    tokens.forEach(function (t) {
      var id = unwrap(t);
      if (id) next.push(id);
    });
    if (next.length) LAST_TOKENS = next;
  }
  function tokensForRefresh() {
    var ids = [];
    JOBS.forEach(function (j) {
      var id = unwrap(j.id);
      if (id) ids.push(id);
    });
    return ids.length ? ids : LAST_TOKENS.slice();
  }
  function hasActiveJobs() {
    for (var i = 0; i < JOBS.length; i++) {
      if (ACTIVE.indexOf(JOBS[i].status) >= 0) return true;
    }
    return false;
  }
  function autoWatching() {
    return loaded && hasActiveJobs() && autoTicks < AUTO_MAX && autoFails < AUTO_FAILS;
  }
  function syncLiveBadge() {
    var el = document.getElementById("qj-live");
    var btn = document.getElementById("qj-refresh");
    var on = autoWatching() || (refreshing && refreshMode === "auto");
    if (el) {
      el.hidden = !on;
      el.setAttribute("aria-label", "Auto-updating while jobs are in progress");
    }
    if (btn) btn.hidden = !!on;
  }
  function stopAutoRefresh() {
    if (autoTimer != null) { window.clearTimeout(autoTimer); autoTimer = null; }
    syncLiveBadge();
  }
  function scheduleAutoRefresh() {
    stopAutoRefresh();
    if (!loaded || refreshing || !hasActiveJobs() || autoTicks >= AUTO_MAX) return;
    if (typeof document !== "undefined" && document.hidden) return;
    autoTimer = window.setTimeout(function () { refreshJobs("auto"); }, autoTicks === 0 ? 400 : AUTO_MS);
    syncLiveBadge();
  }
  function setRefreshing(on) {
    refreshing = !!on;
    var btn = document.getElementById("qj-refresh");
    if (!btn) return;
    btn.disabled = refreshing;
    btn.setAttribute("aria-busy", refreshing ? "true" : "false");
    var icon = btn.querySelector("[data-refresh-icon]");
    if (icon) icon.className = refreshing ? "qj-spin" : "";
    syncLiveBadge();
  }
  function applyCallResult(res) {
    var out = extractOutput(res);
    if (!out) out = extractOutput({ structuredContent: res });
    return !!(out && applyJobs(out));
  }
  function isTerminal(status) {
    return TERMINAL.indexOf(status) >= 0;
  }
  function jobIds(jobs) {
    var ids = [];
    if (!jobs) return ids;
    jobs.forEach(function (j) {
      var id = unwrap(j && j.id);
      if (id) ids.push(id);
    });
    return ids;
  }
  function tokenOverlap(a, b) {
    var seen = {};
    a.forEach(function (t) { seen[unwrap(t)] = true; });
    for (var i = 0; i < b.length; i++) {
      if (seen[unwrap(b[i])]) return true;
    }
    return false;
  }
  function mergeJobs(incoming) {
    var prevById = {};
    JOBS.forEach(function (j) {
      var id = unwrap(j.id);
      if (id) prevById[id] = j;
    });
    var seen = {};
    var next = incoming.map(function (j) {
      var id = unwrap(j && j.id);
      if (id) seen[id] = true;
      var prev = id ? prevById[id] : null;
      // ChatGPT remounts this iframe and replays the first / mid-flight
      // list_jobs snapshot. Never let completed/error walk back to
      // downloading/encoding for the same id.
      if (prev && isTerminal(prev.status) && !isTerminal(j.status)) return prev;
      return j;
    });
    JOBS.forEach(function (j) {
      var id = unwrap(j.id);
      if (id && !seen[id] && isTerminal(j.status) && LAST_TOKENS.indexOf(id) >= 0) {
        next.push(j);
      }
    });
    return next;
  }
  function snapshotKey(jobs, tokens) {
    return JSON.stringify({
      t: tokens,
      f: filter,
      o: open,
      j: (jobs || []).map(function (j) {
        return [unwrap(j.id), j.status, j.percent, (j.outputs && j.outputs.length) || 0];
      })
    });
  }
  function persistState() {
    if (!loaded) return;
    var key = snapshotKey(JOBS, LAST_TOKENS);
    if (key === persistKey) return;
    persistKey = key;
    try {
      if (window.openai && typeof window.openai.setWidgetState === "function") {
        window.openai.setWidgetState({
          jobs: JOBS,
          tokens: LAST_TOKENS.slice(),
          filter: filter,
          open: open
        });
      }
    } catch (e) {}
  }
  function readWidgetState() {
    try {
      var s = window.openai && window.openai.widgetState;
      if (!s) return null;
      if (Array.isArray(s.jobs)) return s;
      if (s.structuredContent && Array.isArray(s.structuredContent.jobs)) return s.structuredContent;
    } catch (e) {}
    return null;
  }
  function readToolInput() {
    try { if (window.openai && window.openai.toolInput) return window.openai.toolInput; } catch (e) {}
    return null;
  }
  function rememberInput(inp) {
    if (!inp) return;
    if (Array.isArray(inp.task_tokens)) rememberTokens(inp.task_tokens);
    else if (inp.arguments && Array.isArray(inp.arguments.task_tokens)) rememberTokens(inp.arguments.task_tokens);
  }
  function applyPersisted(state) {
    if (!state || !Array.isArray(state.jobs)) return false;
    if (typeof state.filter === "string") filter = state.filter;
    if (state.open !== undefined) open = state.open;
    if (Array.isArray(state.tokens)) rememberTokens(state.tokens);
    var ok = applyJobs(state);
    if (ok) hostOutputLocked = true;
    return ok;
  }
  function collectBootTokens() {
    rememberInput(readToolInput());
    var state = readWidgetState();
    if (state) {
      if (typeof state.filter === "string") filter = state.filter;
      if (state.open !== undefined) open = state.open;
      if (Array.isArray(state.tokens)) rememberTokens(state.tokens);
      if (Array.isArray(state.jobs)) rememberTokens(jobIds(state.jobs));
    }
    var out = readOpenAiOutput();
    if (out && Array.isArray(out.jobs)) rememberTokens(jobIds(out.jobs));
  }
  function emptyCardNote(out) {
    if (!out || !Array.isArray(out.jobs) || out.jobs.length) return "";
    return unwrap(out.client_note);
  }
  function showEmptyCardNote(msg) {
    loaded = true;
    hostOutputLocked = true;
    stopAutoRefresh();
    var summary = document.getElementById("qj-summary");
    if (summary) summary.textContent = "";
    var filters = document.getElementById("qj-filters");
    if (filters) filters.style.display = "none";
    var btn = document.getElementById("qj-refresh");
    if (btn) btn.hidden = true;
    var list = document.getElementById("qj-list");
    if (list) {
      list.innerHTML = '<p style="padding:24px 16px;margin:0;font-size:13px;color:var(--text-secondary);">' + text(msg) + "</p>";
    }
    reportSize();
  }
  function bootFromHost() {
    var noted = emptyCardNote(readOpenAiOutput());
    if (noted) { showEmptyCardNote(noted); return; }
    collectBootTokens();
    if (hostOutputLocked || refreshing) return;
    if (!tokensForRefresh().length) return;
    // Do not paint the host's first list_jobs snapshot — Cursor (and
    // ChatGPT remounts) replay that as downloading/queued. Stay on the
    // loader until refresh_jobs returns the live status.
    refreshJobs("boot");
  }
  function finishRefresh(ok) {
    var mode = refreshMode;
    if (!refreshing && refreshCallId == null) return;
    if (refreshTimer != null) { window.clearTimeout(refreshTimer); refreshTimer = null; }
    refreshCallId = null;
    refreshMode = null;
    setRefreshing(false);
    if (ok) {
      autoFails = 0;
      if (mode === "auto") autoTicks += 1;
    } else if (mode === "manual") {
      var tokens = tokensForRefresh();
      if (tokens.length) {
        sendPrompt("Refresh the status of these Qencode jobs: " + tokens.join(", "));
      }
    } else {
      if (mode === "boot" && !loaded) {
        hostOutputLocked = false;
        if (!applyPersisted(readWidgetState())) applyJobs(readOpenAiOutput());
        if (loaded) hostOutputLocked = true;
      }
      autoFails += 1;
      if (autoFails >= AUTO_FAILS) {
        syncLiveBadge();
        return;
      }
    }
    scheduleAutoRefresh();
  }
  function refreshJobs(mode) {
    mode = mode || "manual";
    var tokens = tokensForRefresh();
    if (!tokens.length || refreshing) return;
    stopAutoRefresh();
    rememberTokens(tokens);
    refreshMode = mode;
    if (mode === "boot") hostOutputLocked = true;
    if (mode === "manual") setRefreshing(true);
    else { refreshing = true; syncLiveBadge(); }
    if (refreshTimer != null) window.clearTimeout(refreshTimer);
    refreshTimer = window.setTimeout(function () { finishRefresh(false); }, 10000);
    var args = { task_tokens: tokens };
    try {
      if (window.openai && typeof window.openai.callTool === "function") {
        Promise.resolve(window.openai.callTool(REFRESH_TOOL, args)).then(function (res) {
          var ok = applyCallResult(res);
          if (ok) hostOutputLocked = true;
          if (refreshing) finishRefresh(ok);
        }).catch(function () { if (refreshing) finishRefresh(false); });
        return;
      }
    } catch (e) {}
    refreshCallId = sendRequest("tools/call", { name: REFRESH_TOOL, arguments: args });
  }
  function readOpenAiOutput() {
    try { if (window.openai && window.openai.toolOutput) return window.openai.toolOutput; } catch (e) {}
    return null;
  }
  function applyJobs(out) {
    if (!out || !Array.isArray(out.jobs)) return false;
    var incomingIds = jobIds(out.jobs);
    var watched = jobIds(JOBS);
    if (!watched.length) watched = LAST_TOKENS.slice();
    if (watched.length && incomingIds.length && !tokenOverlap(watched, incomingIds)) {
      return false;
    }
    loaded = true;
    JOBS = mergeJobs(out.jobs);
    rememberTokens(JOBS.map(function (j) { return j.id; }));
    persistState();
    renderFilters();
    render();
    if (!refreshing) scheduleAutoRefresh();
    return true;
  }

  document.addEventListener("click", function (e) {
    var t = e.target && e.target.nodeType === 1 ? e.target : (e.target && e.target.parentElement);
    if (!t || typeof t.closest !== "function") return;
    var refresh = t.closest("[data-refresh]");
    if (refresh) {
      e.preventDefault();
      e.stopPropagation();
      refreshJobs();
      return;
    }
    var copy = t.closest("[data-copy]");
    if (copy) {
      e.preventDefault();
      e.stopPropagation();
      copyJobId(copy.getAttribute("data-copy") || copy.dataset.copy, copy);
      return;
    }
    var link = t.closest("[data-openurl]");
    if (link) {
      e.preventDefault();
      e.stopPropagation();
      openLink(link.dataset.openurl);
      return;
    }
    var f = t.closest("[data-filter]");
    if (f) { filter = f.dataset.filter; open = null; persistState(); renderFilters(); render(); return; }
    var row = t.closest("[data-row]");
    if (row) { open = open === row.dataset.row ? null : row.dataset.row; persistState(); render(); }
  });

  window.addEventListener("message", function (ev) {
    var d = ev && ev.data;
    if (!d) return;
    if (refreshCallId != null && d.id === refreshCallId) {
      if (d.error) { finishRefresh(false); return; }
      var ok = applyCallResult(d.result);
      if (ok) hostOutputLocked = true;
      finishRefresh(ok);
      return;
    }
    if (initId != null && d.id === initId && d.result) {
      sendNotification("ui/notifications/initialized", {});
      applyHostContext(d.result.hostContext);
      if (d.result.hostContext && d.result.hostContext.toolInfo) {
        rememberInput(d.result.hostContext.toolInfo.arguments);
        rememberInput(d.result.hostContext.toolInfo);
      }
      bootFromHost();
      reportSize();
      return;
    }
    if (d.method === "ui/notifications/tool-input") {
      rememberInput(d.params || {});
      if (!hostOutputLocked && !refreshing) bootFromHost();
      return;
    }
    if (d.method === "ui/notifications/tool-result") {
      if (refreshing) {
        var applied = applyCallResult(d.params);
        if (applied) hostOutputLocked = true;
        finishRefresh(applied);
        return;
      }
      var peek = extractOutput(d.params);
      var note = emptyCardNote(peek);
      if (note) { showEmptyCardNote(note); return; }
      if (peek && Array.isArray(peek.jobs)) rememberTokens(jobIds(peek.jobs));
      if (!hostOutputLocked) bootFromHost();
      return;
    }
    if (d.method === "ui/notifications/host-context-changed") {
      applyHostContext(d.params);
      return;
    }
    if (d.toolOutput) {
      if (Array.isArray(d.toolOutput.jobs)) rememberTokens(jobIds(d.toolOutput.jobs));
      if (!hostOutputLocked && !refreshing) bootFromHost();
      return;
    }
    if (d.params && d.params.toolOutput) {
      if (Array.isArray(d.params.toolOutput.jobs)) rememberTokens(jobIds(d.params.toolOutput.jobs));
      if (!hostOutputLocked && !refreshing) bootFromHost();
      return;
    }
  });
  window.addEventListener("openai:set_globals", function () { bootFromHost(); });
  document.addEventListener("visibilitychange", function () {
    if (document.hidden) stopAutoRefresh();
    else scheduleAutoRefresh();
  });

  try {
    initId = sendRequest("ui/initialize", {
      protocolVersion: "2026-01-26",
      appCapabilities: { availableDisplayModes: ["inline", "fullscreen"] },
      appInfo: { name: "qencode-jobs", version: WIDGET_VERSION }
    });
  } catch (e) {}
  try {
    if (window.ResizeObserver) {
      var ro = new ResizeObserver(function () { reportSize(); });
      var card = document.querySelector(".qj-card");
      if (card) ro.observe(card);
    }
  } catch (e) {}
  window.addEventListener("load", reportSize);
  unwedgeHostFrame();
  bootFromHost();
  renderFilters();
  render();
})();
</script>
</body>
</html>
"""


def render_jobs_widget_html() -> str:
    """Render the jobs-list widget HTML (called per ``resources/read``)."""
    return _JOBS_WIDGET_TEMPLATE.replace(
        "__WIDGET_VERSION_JSON__", json.dumps(JOBS_WIDGET_VERSION)
    )


def register_jobs_widget(mcp: MCPServer) -> None:
    """Register the jobs-list widget as an MCP Apps UI resource."""
    _patch_template_function_resource()
    meta = build_jobs_widget_meta()
    meta_supported = widget_csp_meta_supported()
    if not meta_supported:
        logger.error(
            "mcp SDK predates resource _meta (needs >=1.26): the jobs widget "
            "openai/widgetDomain will NOT be sent."
        )
    kwargs: dict = {
        "uri": JOBS_WIDGET_URI,
        "name": "Qencode Jobs",
        "title": "Qencode Jobs",
        "description": (
            "Inline transcoding-jobs list widget: status badges, filters, "
            "and output URLs for jobs from this conversation."
        ),
        "mime_type": PLAYER_WIDGET_MIME,
        "fn": render_jobs_widget_html,
    }
    if meta_supported:
        kwargs["meta"] = meta
    mcp.add_resource(_AppUIResource(**kwargs))

    @mcp.resource(
        JOBS_WIDGET_URI_TEMPLATE,
        name="Qencode Jobs (versioned)",
        title="Qencode Jobs",
        description=(
            "Inline transcoding-jobs list widget: status badges, filters, "
            "and output URLs for jobs from this conversation."
        ),
        mime_type=PLAYER_WIDGET_MIME,
    )
    def _jobs_widget_any_version(version: str) -> str:  # noqa: ARG001
        return render_jobs_widget_html()

    templates = getattr(mcp, "_resource_manager", None)
    if templates is not None:
        stored = templates._templates.get(JOBS_WIDGET_URI_TEMPLATE)
        if stored is not None and hasattr(stored, "model_copy"):
            templates._templates[JOBS_WIDGET_URI_TEMPLATE] = stored.model_copy(
                update={"meta": meta}
            )
