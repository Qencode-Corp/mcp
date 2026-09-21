"""Inline MCP Apps UI widget: the Qencode video player.

Host-by-host CSP, HLS routing, sizing, and the Grok proxy scrollbar are
documented in ``docs/mcp-widgets.md``.

This follows the MCP Apps
extension (official since Jan 2026, supported by Claude + ChatGPT + others):

* A tool (`open_player`) advertises ``_meta.ui.resourceUri`` pointing at the
  ``ui://`` resource registered here, plus the ChatGPT compatibility alias
  ``_meta["openai/outputTemplate"]`` with the same URI.
* This resource is served with the MCP Apps MIME type
  ``text/html;profile=mcp-app`` so the host renders it in a sandboxed iframe
  instead of showing the HTML source.
* The host pipes the tool's structured result into the iframe; the widget
  reads it (``window.openai.toolOutput`` on ChatGPT, or the ``openai:set_globals``
  / ``message`` bridge events) and boots the Qencode player.

Security note: the ``licenseKey`` used here is a PUBLIC client-side site-key
(like a reCAPTCHA site-key), NOT a credential. No Qencode API key, bearer
token, or portal session token ever reaches the widget. The ``open_player``
tool resolves a per-user key from the portal derive response — falling back to
the shared ``QENCODE_PLAYER_LICENSE_KEY`` when the portal mints none — and
passes it in the tool output (``license_key``); the widget uses only that. It
reports that no license key is configured only if both are missing.
"""

from __future__ import annotations

import json
import logging
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _pkg_version
from urllib.parse import urlsplit

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.resources import FunctionResource
from pydantic import Field

from ..config import config

logger = logging.getLogger(__name__)

PLAYER_WIDGET_MIME = "text/html;profile=mcp-app"

# Public HTTP path on this RS that serves the nested player embed (see
# ``render_player_embed_html``). ChatGPT's widget sandbox often blocks
# ``media-src blob:`` needed for MSE HLS; the embed runs on the RS origin
# with its own CSP that allows ``blob:``, while ``https://*`` for ChatGPT is
# preserved on the parent widget.
PLAYER_EMBED_PATH = "/player-embed.html"

# Widget cache key for ChatGPT, bumped BY HAND when the player HTML, its CSP or
# the embed changes. A per-deploy id (timestamp) busts the cache automatically
# but leaks into every tool title in the client's permission list, which is not
# worth it — restarts far outnumber widget changes.
WIDGET_VERSION = "v17"

# Canonical URI the ``open_player`` tool points at.
PLAYER_WIDGET_URI = f"ui://widget/qencode-player-{WIDGET_VERSION}.html"

# URI template so ANY prior ``ui://widget/qencode-player-<id>.html`` still
# resolves after a deploy (clients cache the tool's resourceUri). Without this,
# a ChatGPT session that still points at yesterday's SHA gets
# "Failed to fetch template" / Unknown resource.
PLAYER_WIDGET_URI_TEMPLATE = "ui://widget/qencode-player-{version}.html"

# Fixed historical URIs from before auto build-ids (v4–v10 era). Keep serving
# current HTML under these names. Newer SHA-based URIs are covered by the
# template above — do NOT append every deploy SHA here.
PLAYER_WIDGET_LEGACY_URIS = (
    "ui://widget/qencode-player.html",
    "ui://widget/qencode-player-v4.html",
    "ui://widget/qencode-player-v5.html",
    "ui://widget/qencode-player-v6.html",
    "ui://widget/qencode-player-v7.html",
    "ui://widget/qencode-player-v8.html",
    "ui://widget/qencode-player-v9.html",
    "ui://widget/qencode-player-v10.html",
)

# CSP allowlist for the sandboxed iframe — HOST-SPECIFIC by design.
#
# The two ecosystems enforce CSP oppositely, so we declare DIFFERENT lists per
# host key (verified live on QA):
#
# * ChatGPT reads ``openai/widgetCSP`` and HONORS a broad ``https://*`` wildcard
#   — with it, the player streams a playback URL from ANY https origin (confirmed:
#   an external mp4 played). So for ChatGPT we open it up: any transcoded/hosted
#   output plays without maintaining a domain list.
# * Claude / Cursor (and other MCP Apps hosts) read ``ui.csp`` and REJECT broad
#   tokens: a bare ``https://*`` or the ``https:`` scheme-source POISONS the whole
#   list — the host drops every source (incl. the player bootstrapper) and falls
#   back to restrictive defaults, so even a valid Qencode URL fails with "player
#   script failed to load". These hosts also apply a restrictive default when the
#   CSP is OMITTED entirely. So for them we MUST ship an explicit allowlist.
#
# Net effect: ChatGPT = play anything; Claude/Cursor = Qencode-hosted output only
# (``*.qencode.com`` / per-account CloudFront + the player bootstrapper host).
# For a specific third-party origin on Claude/Cursor, add it to the strict lists.
#
# ChatGPT applies BOTH keys, but ``openai/widgetCSP`` takes DOMAINS only, and a
# scheme-source there (``blob:`` / ``data:``) 424s the WHOLE connector — every
# tool dies, not just the player (openai-apps-sdk-examples#109). That constraint
# is hard and independently confirmed, so the ChatGPT lists stay https-only and
# MSE there goes through the nested ``/player-embed.html`` embed, which sets
# ``blob:`` in its own HTTP response CSP.
#
# ``ui.csp`` (Claude / Cursor) is the opposite: they block ``frame-src``, so the
# nested embed is unavailable and in-widget MSE is the only path — which needs
# ``blob:`` in this allowlist. It is listed there; see the note on
# ``_CSP_STRICT_RESOURCE_DOMAINS``.
#
# When ChatGPT still blocks ``media-src blob:`` (it cannot carry the scheme in
# ``openai/widgetCSP``), the widget nests an iframe to ``PLAYER_EMBED_PATH``
# on this RS. That needs ``frameDomains`` / ``frame_domains`` pointing at the
# RS origin — without losing ``https://*``.


def resource_origin() -> str:
    """Origin of this RS (scheme + host[+port]), used for the nested embed."""
    parts = urlsplit(config.RESOURCE_URL)
    return f"{parts.scheme}://{parts.netloc}"


def player_embed_url() -> str:
    """Absolute URL of the nested player embed served by this RS."""
    return f"{resource_origin().rstrip('/')}{PLAYER_EMBED_PATH}"


def resource_host() -> str:
    """Bare host of this RS (no scheme/port) for ``openai/widgetDomain``."""
    return urlsplit(config.RESOURCE_URL).hostname or ""


# Permissive list handed to ChatGPT via ``openai/widgetCSP``.
_CSP_CHATGPT_CONNECT_DOMAINS = [
    "https://*",
]
_CSP_CHATGPT_RESOURCE_DOMAINS = [
    "https://*",
]

# Strict allowlist handed to Claude / Cursor via the MCP Apps ``ui.csp``.
# ``script-src`` needs the player bootstrapper host; ``connect-src``/``media-src``
# need wherever the manifests + segments live.
_CSP_STRICT_CONNECT_DOMAINS = [
    "https://player-static.qencode.com",
    "https://*.cloudfront.net",
    "https://*.s3.qencode.com",
    "https://*.qencode.com",
    # hls.js builds its demuxer worker from a ``blob:`` URL, so in-widget MSE
    # cannot work without this. See the note on the resource list below for why
    # it is back after being removed once.
    "blob:",
]
_CSP_STRICT_RESOURCE_DOMAINS = [
    "https://player-static.qencode.com",
    "https://*.cloudfront.net",
    "https://*.qencode.com",
    # ``media-src blob:`` is mandatory for MSE: hls.js hands the <video> element
    # a MediaSource blob URL, and ``srcObject`` (the only alternative) is
    # Safari-only.
    #
    # This was removed once on the theory that a scheme-source poisons the whole
    # allowlist on Claude/Cursor. That theory came from prod, where the SDK was
    # ``mcp 1.19`` and resource ``_meta`` was never sent at all — the allowlist
    # was not poisoned, it never arrived. With prod on 1.26+ the observation is
    # void, so ``blob:`` is back and must be re-measured on a real host.
    # If it DOES poison the list, the symptom is unmistakable and already
    # instrumented: every origin drops out, the bootstrapper dies as
    # ``script-src-elem``, and the widget's own diagnostic line reports
    # ``policy LACKS player-static``.
    #
    # ChatGPT is different and NOT covered by this list: ``openai/widgetCSP``
    # takes https origins only and 424s the entire connector on a scheme-source,
    # so it keeps using the nested ``/player-embed.html`` embed for MSE.
    "blob:",
]

# Host allowlist the STRICT (Claude / Cursor) CSP can actually load media from —
# kept in lockstep with the ``_CSP_STRICT_*`` lists above. On strict hosts the
# widget sandbox can ONLY reach these origins, so ``open_player`` uses this to
# reject external playback URLs up front (with an actionable message) instead of
# letting the sandbox silently drop them and show "player script failed to load".
STRICT_PLAYBACK_HOSTS = ("qencode.com",)
STRICT_PLAYBACK_HOST_SUFFIXES = (".qencode.com", ".cloudfront.net")
# Human-readable form for user-facing messages.
STRICT_PLAYBACK_ALLOWLIST_HUMAN = "*.qencode.com, *.cloudfront.net"


def is_strict_playback_host(host: str | None) -> bool:
    """True if ``host`` is an origin the strict-CSP player sandbox can load."""
    h = (host or "").strip().lower()
    if not h:
        return False
    return h in STRICT_PLAYBACK_HOSTS or h.endswith(STRICT_PLAYBACK_HOST_SUFFIXES)


def build_widget_meta(*, embed_origin: str | None = None) -> dict:
    """CSP ``_meta`` for the player widget resource.

    ``embed_origin`` defaults to this RS's origin so the nested HLS embed can
    be framed (and opened via ``openExternal``). Kept as a builder (not a
    module constant) so tests can pass an explicit origin without mutating
    process env.
    """
    origin = (embed_origin or resource_origin()).rstrip("/")
    frame_domains = [origin]
    # NEVER put a scheme-source (``blob:`` / ``data:``) in ``openai/widgetCSP``:
    # its arrays are https origins only and a scheme there 424s the whole
    # connector (openai-apps-sdk-examples#109). ``ui.csp`` does carry ``blob:``
    # for in-widget MSE — the two hosts need opposite things, which is why the
    # lists are separate.
    return {
        # ChatGPT scopes the widget's sandbox origin
        # (``{widgetDomain}.web-sandbox.oaiusercontent.com``) from this field.
        # Without it the host has no origin to bind the policy to and does not
        # apply ``openai/widgetCSP`` — which is what the "CSP off" badge means,
        # and why ``frame_domains`` (the nested HLS embed) never took effect.
        # Deliberately NOT mirrored as ``ui.domain``: Claude derives that value
        # itself and refuses the widget if a server supplies one.
        "openai/widgetDomain": resource_host(),
        "openai/widgetCSP": {
            "connect_domains": list(_CSP_CHATGPT_CONNECT_DOMAINS),
            "resource_domains": list(_CSP_CHATGPT_RESOURCE_DOMAINS),
            # Nested embed for MSE/HLS when the host blocks ``media-src blob:``.
            "frame_domains": list(frame_domains),
            # Fallback: open the same embed URL outside the chat sandbox.
            "redirect_domains": list(frame_domains),
        },
        "ui": {
            "csp": {
                "connectDomains": list(_CSP_STRICT_CONNECT_DOMAINS),
                "resourceDomains": list(_CSP_STRICT_RESOURCE_DOMAINS),
                "frameDomains": list(frame_domains),
            }
        },
    }


# Built at import from ``MCP_RESOURCE_URL``. Re-read via ``build_widget_meta()``
# if a test needs a different origin.
WIDGET_META = build_widget_meta()


_WIDGET_TEMPLATE = """<!doctype html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  /* The host sizes the iframe from our reported height, so any overflow shows
     up as scrollbars around the player — and a vertical bar eats width and
     triggers a horizontal one. Clip instead; we report the size we need. */
  html, body { margin: 0; padding: 0; background: #000; overflow: hidden; }
  body { min-height: 48px; position: relative; }
  #qencode-player { width: 100%; max-width: 100%; }
  #qencode-player video { display: block; width: 100%; }
  /* Sits ABOVE the player in normal flow, never over it. As an absolute
     overlay it covered the top of the video and, being out of flow, was
     missing from the reported height — so the host sized the iframe without
     it and clipped the picture (`overflow: hidden` above). It must stay out of
     the area below too, where that same clipping hid it entirely. */
  #status {
    box-sizing: border-box;
    color: #d8d8d8;
    background: rgba(20, 20, 20, 0.92);
    font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
    font-size: 13px;
    line-height: 1.35;
    padding: 10px 12px;
    pointer-events: auto;
    word-break: break-word;
  }
  #status.error { color: #ffe8e8; background: rgba(70, 16, 16, 0.94); }
  #status a { color: #9ecbff; }
  #fallback {
    display: none;
    box-sizing: border-box;
    min-height: 200px;
    padding: 16px 14px;
    color: #eee;
    background: #111;
    font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
    font-size: 14px;
    line-height: 1.4;
  }
  #fallback code {
    display: block;
    margin-top: 10px;
    padding: 8px;
    background: #000;
    color: #9ecbff;
    font-size: 11px;
    word-break: break-all;
  }
  #fallback button {
    margin-top: 12px;
    padding: 8px 12px;
    border: 0;
    border-radius: 6px;
    background: #2b6cb0;
    color: #fff;
    font-size: 14px;
    cursor: pointer;
  }
</style>
</head>
<body>
  <div id="status">Loading Qencode player…</div>
  <div id="qencode-player"></div>
  <div id="fallback"></div>
  <script src="https://player-static.qencode.com/release/qencode-bootstrapper.min.js"></script>
  <script>
  (function () {
    var PLAYER_ENV = __PLAYER_ENV_JSON__;
    var WIDGET_VERSION = __WIDGET_VERSION_JSON__;
    var EMBED_URL = __EMBED_URL_JSON__;
    var started = false;
    var pendingOut = null;
    var nextId = 1;
    var initId = null;
    var nestedEmbedActive = false;
    var nestedEmbedBlocked = false;
    var SOURCE_URL = "";

    function status(msg, isError) {
      var el = document.getElementById("status");
      if (!el) return;
      el.textContent = msg || "";
      el.style.display = msg ? "block" : "none";
      el.className = isError ? "error" : "";
      setTimeout(reportSize, 50);
    }

    // A sandbox that refuses the media leaves the player showing a bare
    // "Error Code 4", which looks identical to a dead URL. Hosts differ in
    // what their CSP grants — MSE-backed HLS additionally needs `blob:` in
    // media-src/worker-src — so record the violated directive and the media
    // error code rather than letting the difference stay invisible.
    var diagnostics = [];
    var suppressedViolations = [];
    var lastCspNote = "";
    function renderDiagnostics() {
      if (!diagnostics.length) { status(""); return; }
      status(diagnostics.join(" | ") + " [build " + WIDGET_VERSION + "]", true);
    }
    function reportDiagnostic(msg) {
      if (diagnostics.indexOf(msg) === -1) diagnostics.push(msg);
      renderDiagnostics();
      setTimeout(reportSize, 100);
    }
    // The violation names a blocked URL; that is not enough to tell *why*.
    // ``originalPolicy`` is the CSP the host actually applied — if it lacks
    // player-static, the allowlist was dropped (scheme-source poison or the
    // host ignored ``ui.csp``). If it contains player-static and the script
    // still dies, the block is coming from somewhere else.
    function describeCsp(ev) {
      var policy = String((ev && ev.originalPolicy) || "");
      var bits = [];
      bits.push(policy.indexOf("player-static.qencode.com") >= 0
        ? "policy has player-static"
        : "policy LACKS player-static");
      bits.push(policy.indexOf("blob:") >= 0 ? "policy has blob:" : "policy has no blob:");
      if (ev && ev.disposition) bits.push("disposition=" + ev.disposition);
      try { bits.push("origin=" + location.origin); } catch (e) {}
      bits.push("env=" + PLAYER_ENV);
      var directive = String((ev && (ev.effectiveDirective || ev.violatedDirective)) || "");
      var name = directive.split(" ")[0];
      if (name && /^[a-z0-9-]+$/i.test(name) && policy) {
        var match = policy.match(new RegExp("(?:^|;)\\s*" + name + "\\s+([^;]+)"));
        if (match) bits.push("applied " + name + ": " + match[1].trim());
      }
      return bits.join(" | ");
    }

    document.addEventListener("securitypolicyviolation", function (ev) {
      var directive = ev.violatedDirective || "unknown directive";
      var blocked = ev.blockedURI || "unknown source";
      lastCspNote = describeCsp(ev);
      // Two violations are unfixable from the server side and harmless, so we
      // stay quiet rather than put a permanent warning under every video:
      //   * font-src -> data — the player's inlined icon font. Hosts strip
      //     `data:` from the allowlist; the same font loads from
      //     player-static, so the control bar renders either way.
      //   * script-src -> eval — hls.js evals its worker body. Needs
      //     `'unsafe-eval'`, which the domain allowlist cannot express;
      //     playback works without it (worker path falls back to main thread).
      // A script-src violation with a real URL still gets reported — that one
      // means a script we depend on was actually blocked.
      // ...but keep them, because "harmless" only holds while playback works.
      // A silent Media error 4 with no violation on screen is unreadable; these
      // get attached to the media-error line if one ever appears.
      if (
        directive.indexOf("font-src") === 0 ||
        (directive.indexOf("script-src") === 0 && blocked === "eval")
      ) {
        var note = directive + " -> " + blocked;
        if (suppressedViolations.indexOf(note) === -1) suppressedViolations.push(note);
        return;
      }
      // Nested iframe blocked — show the external-open fallback immediately.
      if (
        nestedEmbedActive &&
        (directive.indexOf("frame-src") === 0 ||
         directive.indexOf("child-src") === 0)
      ) {
        if (pendingOut) recoverToInWidget(pendingOut, "frame-src blocked");
        return;
      }
      // ChatGPT (and some other hosts) block MSE's blob: MediaSource URL in
      // media-src even when we declare blob: in ui.csp. Fall back to the
      // nested RS embed, which has its own CSP allowing blob: — without
      // dropping ChatGPT's https://* allowlist on the parent widget.
      if (
        !nestedEmbedActive &&
        pendingOut &&
        hasKey(pendingOut) &&
        directive.indexOf("media-src") === 0 &&
        String(blocked).indexOf("blob") === 0
      ) {
        reportDiagnostic("Blocked by this client's CSP: " + directive + " -> " + blocked);
        if (lastCspNote) reportDiagnostic(lastCspNote);
        if (nestedEmbedBlocked) {
          // Both paths are closed on this host — nothing left but opening the
          // player outside the chat.
          showNestedFallback(pendingOut, "in-widget blob: and nested embed both blocked");
        } else {
          mountNestedEmbed(
            pendingOut,
            "Retrying via nested embed (host blocked media-src blob)"
          );
        }
        return;
      }
      reportDiagnostic("Blocked by this client's CSP: " + directive + " -> " + blocked);
      if (lastCspNote) reportDiagnostic(lastCspNote);
    });

    var MEDIA_ERROR_NAMES = {
      1: "aborted",
      2: "network error",
      3: "decode error",
      4: "source not supported"
    };
    // The player builds its <video> asynchronously, so the caller polls until
    // this finds one to attach to.
    // "Source not supported" is what a browser says for an expired link just as
    // much as for a bad codec. Qencode's no-destination outputs live in a
    // 24-hour temp bucket, so a dead URL is the likelier cause — name it.
    function probeSource(url, baseMsg) {
      if (!url || url.indexOf("http") !== 0) return;
      try {
        fetch(url, { method: "GET", cache: "no-store" }).then(
          function (r) {
            if (!r.ok) {
              reportDiagnostic(
                baseMsg + " | source returned HTTP " + r.status +
                  (r.status === 403 || r.status === 404
                    ? " — the link is gone (Qencode temp storage expires ~24h)"
                    : "")
              );
            }
          },
          function () {
            reportDiagnostic(baseMsg + " | source unreachable from the sandbox");
          }
        );
      } catch (e) {}
    }

    function watchMediaErrors() {
      var video = document.querySelector("#qencode-player video");
      if (!video) return false;
      // Let the player size itself; only re-report once the real dimensions
      // are known. Forcing a height here fought the player's own layout.
      video.addEventListener("loadedmetadata", reportSize);
      video.addEventListener("error", function () {
        var err = video.error;
        if (!err) return;
        // "Error 4" alone cannot distinguish a dead URL from an HLS engine that
        // never started: a player that skipped MSE hands the raw .m3u8 to the
        // <video>, which no desktop browser but Safari can play. Say which of
        // the two happened, and surface the violations muted above.
        var msg =
          "Media error " + err.code + " (" +
          (MEDIA_ERROR_NAMES[err.code] || "unknown") + ")";
        var current = String(video.currentSrc || video.src || "");
        var viaMse = current.indexOf("blob:") === 0;
        var hasMse = false;
        try { hasMse = typeof window.MediaSource !== "undefined"; } catch (e) {}
        msg += viaMse
          ? " | MSE attached"
          : " | no MSE — raw " +
            (current.split("?")[0].split(".").pop() || "source").slice(0, 8) +
            " handed to <video>, MediaSource " +
            (hasMse ? "available" : "MISSING");
        if (suppressedViolations.length) {
          msg += " | muted CSP: " + suppressedViolations.join(", ");
        }
        reportDiagnostic(msg);
        probeSource(current.indexOf("blob:") === 0 ? SOURCE_URL : current, msg);
      });
      return true;
    }

    function sendRequest(method, params) {
      var id = nextId++;
      try {
        parent.postMessage({ jsonrpc: "2.0", id: id, method: method, params: params || {} }, "*");
      } catch (e) {}
      return id;
    }
    function sendNotification(method, params) {
      try {
        parent.postMessage({ jsonrpc: "2.0", method: method, params: params || {} }, "*");
      } catch (e) {}
    }
    /* Grok's sandbox proxy (mcp-sandbox.grokusercontent.com) sizes the frame
       it puts us in with `width/height: 100%` but never `display: block`, so
       the inline replaced element keeps baseline descender space under it.
       The proxy document is then a few px taller than the viewport the host
       sized from our reported height: a permanent scrollbar plus a strip of
       the proxy's white canvas under the card, on every MCP app there, the
       player and the jobs list alike. The gap does not scale with height, so
       reporting less cannot cancel it. The proxy builds our frame as
       `about:blank` + document.write with no sandbox attribute, so we inherit
       its origin and can supply the missing line. `frameElement` is null
       wherever the host isolates the frame properly, and the computed-style
       guard makes this a no-op on hosts that already block-level it. Kept in
       sync with the copy in jobs_widget.py — a test compares the two. */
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
    function reportSize() {
      unwedgeHostFrame();
      // Sum the visible children as well: with `overflow: hidden` a clipped
      // document can report a scrollHeight no larger than the box it was
      // already squeezed into, which latches the widget at a short height and
      // crops the video permanently.
      var stacked = 0;
      ["status", "qencode-player", "fallback"].forEach(function (id) {
        var el = document.getElementById(id);
        if (el && el.style.display !== "none") stacked += el.offsetHeight || 0;
      });
      var h = Math.max(
        document.body ? document.body.scrollHeight : 0,
        document.documentElement ? document.documentElement.scrollHeight : 0,
        stacked,
        48
      );
      var w = document.documentElement ? document.documentElement.clientWidth : 0;
      // Flat ``{width, height}`` FIRST: that is the shape Claude reads, and
      // wrapping it in ``dimensions`` (a newer spec revision) made the host
      // fall back to a default height and crop the video. Send both — the
      // report is idempotent, and hosts ignore the shape they don't know.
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

    function extractOutput(params) {
      if (!params) return null;
      if (params.structuredContent && params.structuredContent.source_url) {
        return params.structuredContent;
      }
      if (params.arguments && params.arguments.source_url) {
        return params.arguments;
      }
      if (params.content && params.content.length) {
        for (var i = 0; i < params.content.length; i++) {
          var c = params.content[i];
          if (c && c.type === "text" && c.text) {
            try {
              var parsed = JSON.parse(c.text);
              if (parsed && parsed.source_url) return parsed;
            } catch (e) {}
          }
        }
      }
      return null;
    }
    function readOpenAiOutput() {
      try {
        if (window.openai && window.openai.toolOutput) return window.openai.toolOutput;
      } catch (e) {}
      return null;
    }

    // Prefer nested RS embed when the server says so (HLS/DASH → MSE needs
    // blob:, which ChatGPT/Codex often block). Do NOT rely only on
    // window.openai — Codex Apps often omit it, which left HLS on the broken
    // in-widget path. Progressive MP4 keeps prefer_nested_embed=false.
    function prefersNestedEmbed(out) {
      if (out && out.prefer_nested_embed === true) return true;
      if (out && out.prefer_nested_embed === false) return false;
      try { return !!(window.openai); } catch (e) { return false; }
    }

    // ChatGPT's sandbox often drops parent→iframe postMessage. Put the
    // init payload in the fragment (not sent as Referer) so the embed can
    // mount without messaging. postMessage remains a backup.
    function encodeEmbedPayload(payload) {
      try {
        return btoa(unescape(encodeURIComponent(JSON.stringify(payload))));
      } catch (e) {
        return "";
      }
    }

    function embedUrlFor(out) {
      var payload = {
        source_url: out.source_url,
        license_key: out.license_key,
        source_type: out.source_type || null,
        poster_url: out.poster_url || null,
        title: out.title || null,
        env: PLAYER_ENV
      };
      var encoded = encodeEmbedPayload(payload);
      return encoded ? (EMBED_URL + "#" + encoded) : EMBED_URL;
    }

    function openEmbedExternally(url) {
      try {
        if (window.openai && typeof window.openai.openExternal === "function") {
          window.openai.openExternal({ href: url });
          return true;
        }
      } catch (e) {}
      try {
        window.open(url, "_blank", "noopener,noreferrer");
        return true;
      } catch (e2) {}
      return false;
    }

    // A host that blocks the nested iframe (Claude, Cursor) is exactly the kind
    // that grants ``blob:`` to the widget itself, so in-widget MSE is the
    // recovery path. The external-open button is reserved for hosts where BOTH
    // paths are closed — reaching it directly from a frame-src block would
    // strand HLS that plays perfectly well here.
    function recoverToInWidget(out, why) {
      if (nestedEmbedBlocked) return;
      nestedEmbedBlocked = true;
      nestedEmbedActive = false;
      if (typeof qPlayer !== "function") {
        showNestedFallback(out, why);
        return;
      }
      var host = document.getElementById("qencode-player");
      if (host) host.innerHTML = "";
      var panel = document.getElementById("fallback");
      if (panel) panel.style.display = "none";
      started = true;
      // Expected on these hosts, not a failure worth a red bar over a working
      // player. A genuine in-widget failure re-reports itself below.
      diagnostics = [];
      mount(out);
    }

    function showNestedFallback(out, why) {
      var host = document.getElementById("qencode-player");
      var panel = document.getElementById("fallback");
      if (!panel) return;
      var url = embedUrlFor(out);
      if (host) host.innerHTML = "";
      panel.style.display = "block";
      panel.innerHTML = "";
      var title = document.createElement("div");
      title.textContent =
        "HLS cannot play inside this chat sandbox (" +
        (why || "nested embed blocked") +
        "). Open the player outside the chat:";
      panel.appendChild(title);
      var btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = "Open HLS player";
      btn.addEventListener("click", function () {
        if (!openEmbedExternally(url)) {
          reportDiagnostic("Could not open external player — copy the URL below.");
        }
      });
      panel.appendChild(btn);
      var code = document.createElement("code");
      code.textContent = url;
      panel.appendChild(code);
      reportDiagnostic(
        "Nested HLS embed unavailable — use Open HLS player (build " +
          WIDGET_VERSION +
          ")"
      );
      setTimeout(reportSize, 100);
    }

    function mountNestedEmbed(out, reason) {
      if (nestedEmbedActive || nestedEmbedBlocked) return;
      if (!EMBED_URL) {
        reportDiagnostic("Nested embed URL is not configured on the server.");
        showNestedFallback(out, "embed URL missing");
        return;
      }
      nestedEmbedActive = true;
      started = true;
      var host = document.getElementById("qencode-player");
      if (!host) return;
      host.innerHTML = "";
      var panel = document.getElementById("fallback");
      if (panel) panel.style.display = "none";

      var payload = {
        source_url: out.source_url,
        license_key: out.license_key,
        source_type: out.source_type || null,
        poster_url: out.poster_url || null,
        title: out.title || null,
        env: PLAYER_ENV
      };
      var src = embedUrlFor(out);
      var iframe = document.createElement("iframe");
      iframe.src = src;
      iframe.title = (out && out.title) || "Qencode Player";
      iframe.setAttribute("allow", "autoplay; fullscreen; encrypted-media");
      iframe.setAttribute("referrerpolicy", "no-referrer");
      iframe.style.cssText =
        "width:100%;border:0;display:block;min-height:240px;background:#000;";
      host.appendChild(iframe);

      // ``ready`` only means the HTML loaded — mount can still fail if the
      // host drops postMessage and the hash was empty. Wait for ``mounted``.
      var embedMounted = false;
      var settled = false;
      function postInit() {
        try {
          iframe.contentWindow.postMessage(
            { type: "qencode-embed-init", payload: payload },
            "*"
          );
        } catch (e) {
          reportDiagnostic("Nested embed postMessage failed: " + e);
        }
      }
      function failNested(why) {
        if (settled || embedMounted) return;
        settled = true;
        recoverToInWidget(out, why);
      }
      iframe.addEventListener("load", postInit);
      iframe.addEventListener("error", function () {
        failNested("iframe error");
      });
      window.addEventListener("message", function (ev) {
        var d = ev && ev.data;
        if (!d || typeof d !== "object") return;
        if (d.type === "qencode-embed-ready") {
          postInit();
          return;
        }
        if (d.type === "qencode-embed-mounted") {
          embedMounted = true;
          settled = true;
          status("");
          return;
        }
        if (d.type === "qencode-embed-size" && d.height) {
          iframe.style.height = Math.max(240, Number(d.height) || 240) + "px";
          reportSize();
          return;
        }
        if (d.type === "qencode-embed-error") {
          reportDiagnostic("Nested embed: " + (d.message || "failed"));
          failNested(d.message || "embed error");
        }
      });
      setTimeout(function () {
        if (!embedMounted) failNested("frame-src blocked or embed unreachable");
      }, 2500);
      if (reason) reportDiagnostic(reason);
      else status("Loading nested HLS embed…");
      setTimeout(reportSize, 300);
    }

    function mount(out) {
      renderDiagnostics();
      // License key resolved by the tool (portal-derived per §6.2, else the
      // shared fallback). No key -> the widget can't init, so bail out instead
      // of calling qPlayer, which would throw and mask this message.
      var licenseKey = out && out.license_key;
      if (!licenseKey) {
        reportDiagnostic("No Qencode player license key configured on the server.");
        setTimeout(reportSize, 300);
        return;
      }
      SOURCE_URL = out.source_url || "";
      var src = { src: out.source_url };
      if (out.source_type) src.type = out.source_type;
      var params = {
        licenseKey: licenseKey,
        videoSources: src,
        env: PLAYER_ENV,
        size: { fluid: true },
        playback: { autoplay: false, muted: false, controls: true }
      };
      if (out.poster_url) params.poster = out.poster_url;
      if (out.title) params.title = out.title;
      try {
        qPlayer("qencode-player", params);
      } catch (e) {
        started = false;
        reportDiagnostic("Failed to initialize player: " + e);
      }
      var watchAttempts = 0;
      var watcher = setInterval(function () {
        watchAttempts += 1;
        if (watchMediaErrors() || watchAttempts > 50) clearInterval(watcher);
      }, 200);
      setTimeout(reportSize, 300);
    }

    function hasKey(out) {
      return !!(out && out.license_key);
    }
    // The tool always emits `license_key` (null when the portal has none), so
    // the property's presence tells a real tool result from the input echo.
    function isToolResult(out) {
      return !!out && Object.prototype.hasOwnProperty.call(out, "license_key");
    }

    // Start once we have both the data and a loaded bootstrapper. If the
    // bootstrapper isn't ready yet, remember the payload and let the poller
    // retry — don't burn the one-shot with a premature "failed to load".
    //
    // MCP Apps hosts deliver the tool INPUT (handshake `toolInfo.arguments`,
    // `ui/notifications/tool-input`) before the result. That echo carries
    // `source_url` but never `license_key`, so mounting on it would boot the
    // player without a key and burn the one-shot `started` flag before the
    // real result lands. Keep it only as a placeholder and wait for a payload
    // that actually carries the key.
    function start(out) {
      if (started) return;
      if (out && out.source_url && (!pendingOut || (hasKey(out) && !hasKey(pendingOut)))) {
        pendingOut = out;
      }
      if (!hasKey(pendingOut)) return;
      if (prefersNestedEmbed(pendingOut)) {
        mountNestedEmbed(pendingOut, null);
        return;
      }
      if (typeof qPlayer !== "function") return;
      started = true;
      mount(pendingOut);
    }

    window.addEventListener("message", function (ev) {
      var d = ev && ev.data;
      if (!d) return;
      // Response to our ui/initialize handshake.
      if (initId != null && d.id === initId && d.result) {
        sendNotification("ui/notifications/initialized", {});
        reportSize();
        var hc = d.result.hostContext || {};
        if (hc.toolInfo && hc.toolInfo.arguments) start(hc.toolInfo.arguments);
        return;
      }
      // Tool data delivered as MCP Apps notifications.
      if (d.method === "ui/notifications/tool-result" ||
          d.method === "ui/notifications/tool-input") {
        start(extractOutput(d.params));
        return;
      }
      // ChatGPT legacy postMessage envelopes.
      if (d.toolOutput) { start(d.toolOutput); return; }
      if (d.params && d.params.toolOutput) { start(d.params.toolOutput); return; }
    });

    // ChatGPT Apps refreshes globals (incl. toolOutput) via this event.
    window.addEventListener("openai:set_globals", function () { start(readOpenAiOutput()); });

    // Kick off the MCP Apps handshake. Hosts hold the iframe hidden until they
    // see ui/initialize + ui/notifications/initialized, so this must run.
    try {
      initId = sendRequest("ui/initialize", {
        protocolVersion: "2026-01-26",
        appCapabilities: { availableDisplayModes: ["inline", "fullscreen"] },
        appInfo: { name: "qencode-player", version: "1.0.0" }
      });
    } catch (e) {}

    // Report height as the DOM grows (esp. once the player mounts) so hosts
    // using flexible dimensions give the iframe a non-zero height.
    try {
      if (window.ResizeObserver) {
        var ro = new ResizeObserver(function () { reportSize(); });
        ro.observe(document.documentElement);
        if (document.body) ro.observe(document.body);
      }
    } catch (e) {}
    window.addEventListener("load", reportSize);
    unwedgeHostFrame();

    // Poll: covers ChatGPT (synchronous window.openai.toolOutput) and the case
    // where the bootstrapper finishes loading after the tool data arrives.
    var attempts = 0;
    var timer = setInterval(function () {
      attempts += 1;
      var o = readOpenAiOutput();
      if (o) start(o); else start(null);
      if (!started && pendingOut && attempts >= 50) {
        if (hasKey(pendingOut)) {
          if (prefersNestedEmbed(pendingOut)) {
            reportDiagnostic("Nested embed failed to start.");
          } else if (typeof qPlayer !== "function") {
            reportDiagnostic(
              "Qencode player script failed to load." +
                (lastCspNote ? " | " + lastCspNote : "")
            );
          }
        } else if (isToolResult(pendingOut)) {
          reportDiagnostic("No Qencode player license key configured on the server.");
        } else {
          reportDiagnostic("The player did not receive the tool result from this client.");
        }
      }
      if (started || attempts > 60) clearInterval(timer);
    }, 200);
    start(readOpenAiOutput());
    reportSize();
  })();
  </script>
</body>
</html>
"""


def render_player_widget_html() -> str:
    """Render the widget HTML with the player env baked in.

    Called per ``resources/read`` so a config change is reflected without a
    process restart. The license key is NOT baked in — it is resolved per-user
    by ``open_player`` and delivered via the tool output. The env value is
    JSON-encoded to safely embed it inside the JS string context.
    """
    return (
        _WIDGET_TEMPLATE.replace(
            "__PLAYER_ENV_JSON__", json.dumps(config.QENCODE_PLAYER_ENV or "prod")
        )
        .replace("__WIDGET_VERSION_JSON__", json.dumps(WIDGET_VERSION))
        .replace("__EMBED_URL_JSON__", json.dumps(player_embed_url()))
    )


# Nested embed page: runs on the RS origin with a response CSP that allows
# ``blob:`` for MSE HLS. The parent ChatGPT widget keeps ``https://*`` and only
# frames this page (``frameDomains``). Claude stays on the in-widget path.
_EMBED_TEMPLATE = """<!doctype html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Qencode Player Embed</title>
<style>
  html, body { margin: 0; padding: 0; background: #000; overflow: hidden; }
  #qencode-player { width: 100%; max-width: 100%; }
  #qencode-player video { display: block; width: 100%; }
  /* Shown until the player is confirmed on screen, so a collapsed or
     stylesheet-less player reads as text instead of a silent black box. */
  #status {
    color: #cfcfcf;
    font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
    font-size: 12px;
    padding: 8px 10px;
  }
</style>
</head>
<body>
  <div id="qencode-player"></div>
  <div id="status">Qencode embed loaded, starting player…</div>
  <script src="https://player-static.qencode.com/release/qencode-bootstrapper.min.js"></script>
  <script>
  (function () {
    var mounted = false;
    function status(msg) {
      var el = document.getElementById("status");
      if (!el) return;
      el.textContent = msg || "";
      el.style.display = msg ? "block" : "none";
      postSize();
    }
    function postSize() {
      var h = Math.max(
        document.body ? document.body.scrollHeight : 0,
        document.documentElement ? document.documentElement.scrollHeight : 0,
        240
      );
      try {
        parent.postMessage({ type: "qencode-embed-size", height: h }, "*");
      } catch (e) {}
    }
    function postError(msg) {
      try {
        parent.postMessage({ type: "qencode-embed-error", message: String(msg || "error") }, "*");
      } catch (e) {}
      status(String(msg || "error"));
    }
    function postMounted() {
      try {
        parent.postMessage({ type: "qencode-embed-mounted" }, "*");
      } catch (e) {}
    }
    function decodeHashPayload() {
      try {
        var raw = (location.hash || "").replace(/^#/, "");
        if (!raw) return null;
        return JSON.parse(decodeURIComponent(escape(atob(raw))));
      } catch (e) {
        return null;
      }
    }
    function mount(payload) {
      if (mounted || !payload || !payload.source_url) return;
      if (!payload.license_key) {
        postError("No Qencode player license key.");
        return;
      }
      if (typeof qPlayer !== "function") {
        postError("Qencode player script failed to load.");
        return;
      }
      mounted = true;
      var src = { src: payload.source_url };
      if (payload.source_type) src.type = payload.source_type;
      var params = {
        licenseKey: payload.license_key,
        videoSources: src,
        env: payload.env || "prod",
        size: { fluid: true },
        playback: { autoplay: false, muted: false, controls: true }
      };
      if (payload.poster_url) params.poster = payload.poster_url;
      if (payload.title) params.title = payload.title;
      try {
        qPlayer("qencode-player", params);
        postMounted();
        verifyRendered();
      } catch (e) {
        mounted = false;
        postError("Failed to initialize player: " + e);
      }
      setTimeout(postSize, 300);
      setTimeout(postSize, 1200);
    }
    // qPlayer can return without throwing and still paint nothing — a blocked
    // stylesheet or chunk leaves a zero-height container. Only clear the
    // status line once real pixels exist; otherwise say what went wrong.
    function verifyRendered() {
      var attempts = 0;
      (function check() {
        attempts += 1;
        var host = document.getElementById("qencode-player");
        var media = host ? host.querySelector("video, iframe") : null;
        var h = media ? Math.round(media.getBoundingClientRect().height) : 0;
        if (media && h > 40) {
          status("");
          postSize();
          return;
        }
        if (attempts >= 12) {
          postError(
            media
              ? "Player rendered at zero height (" + h + "px) — stylesheet blocked?"
              : "Player script ran but produced no <video> element."
          );
          return;
        }
        setTimeout(check, 500);
      })();
    }
    window.addEventListener("message", function (ev) {
      var d = ev && ev.data;
      if (!d || d.type !== "qencode-embed-init") return;
      mount(d.payload || {});
    });
    // Prefer hash init — ChatGPT often drops parent→iframe postMessage.
    var fromHash = decodeHashPayload();
    if (fromHash) {
      mount(fromHash);
    } else {
      status("Waiting for player init…");
    }
    try {
      parent.postMessage({ type: "qencode-embed-ready" }, "*");
    } catch (e) {}
    window.addEventListener("load", postSize);
    try {
      if (window.ResizeObserver) {
        var ro = new ResizeObserver(function () { postSize(); });
        ro.observe(document.documentElement);
        if (document.body) ro.observe(document.body);
      }
    } catch (e) {}
  })();
  </script>
</body>
</html>
"""

# CSP for the nested embed document. ``blob:`` is required for MSE HLS.
#
# Every fetching directive allows ``https:`` because the player bootstrapper
# pulls its stylesheet and further chunks at runtime from origins we do not
# enumerate here. Pinning ``style-src`` to ``'unsafe-inline'`` alone silently
# blocked that stylesheet, collapsing the player to zero height — a black box
# with no error anywhere. This page is unauthenticated, carries no cookies and
# renders no untrusted markup, so matching the host's own permissive playback
# policy costs little.
_PLAYER_EMBED_CSP = (
    "default-src 'none'; "
    "script-src 'unsafe-inline' 'unsafe-eval' https: blob:; "
    "style-src 'unsafe-inline' https:; "
    "img-src https: data: blob:; "
    "font-src https: data:; "
    "connect-src https: blob: data:; "
    "media-src https: blob: data:; "
    "worker-src blob: 'self'; "
    "child-src blob:; "
    "frame-ancestors *; "
    "base-uri 'none'; "
    "object-src 'none'"
)


def render_player_embed_html() -> str:
    """HTML body for ``GET /player-embed.html`` (nested MSE/HLS player)."""
    return _EMBED_TEMPLATE


def player_embed_response_headers() -> dict[str, str]:
    """HTTP headers for the nested embed — CSP here is what unlocks ``blob:``."""
    return {
        "Content-Security-Policy": _PLAYER_EMBED_CSP,
        "Cache-Control": "public, max-age=60",
        # Allow framing from ChatGPT / Claude sandboxes; CSP frame-ancestors
        # is the modern signal (do not set X-Frame-Options: DENY).
    }


class _AppUIResource(FunctionResource):
    """FunctionResource that can carry the MCP Apps MIME type.

    ``FunctionResource.mime_type`` on ``mcp < 1.27`` is constrained by a regex
    (``^[a-z0-9]+/[a-z0-9\\-+.]+$``) that rejects the parameterised MCP Apps
    MIME ``text/html;profile=mcp-app`` (the ``;`` is not allowed). We redefine
    the field without that pattern so the widget can advertise the exact MIME
    hosts key off to render an interactive iframe.
    """

    mime_type: str = Field(default=PLAYER_WIDGET_MIME)


def _patch_template_function_resource() -> None:
    """Make URI-template reads use ``_AppUIResource``.

    ``ResourceTemplate.create_resource`` always constructs the SDK's
    ``FunctionResource``. Exact widget URIs already go through
    ``_AppUIResource``; the ``{version}`` template did not. On ``mcp < 1.27``
    that path raises ``Error creating resource from template`` because
    ``text/html;profile=mcp-app`` fails the mime regex. That is the prod-only
    Cursor failure: the client asks for a cached ``v11``/``v12`` URI, which
    only the template matches, while QA hits the current exact URI.
    """
    from mcp.server.mcpserver.resources import templates as resource_templates

    resource_templates.FunctionResource = _AppUIResource


def mcp_sdk_version() -> str:
    """Installed ``mcp`` SDK version (``unknown`` if metadata is unavailable)."""
    try:
        return _pkg_version("mcp")
    except PackageNotFoundError:  # pragma: no cover - only on odd installs
        return "unknown"


def widget_csp_meta_supported() -> bool:
    """True when this SDK can attach ``_meta`` (the widget CSP) to a resource.

    Below ``mcp`` 1.26 the field does not exist, so ``openai/widgetCSP`` and
    ``ui.csp`` are dropped from ``resources/list`` **silently**. The host then
    falls back to its own default sandbox policy: progressive MP4 still plays
    (``media-src https:``), but MSE/HLS (needs ``blob:``) and the nested embed
    (needs ``frame-src``) do not — an all-black player with no error anywhere.
    ``pyproject`` pins ``mcp==2.2.0`` (meta has existed since 1.26); a
    deployment below that floor is a packaging bug, and this is how it
    becomes visible.
    """
    return "meta" in FunctionResource.model_fields


def register_player_widget(mcp: MCPServer) -> None:
    """Register the player widget as an MCP Apps UI resource.

    Registered under the current versioned URI the tool points at, plus every
    fixed historical URI, plus a ``{version}`` template so SHA-based URIs from
    prior deploys still resolve to the current HTML (ChatGPT caches the tool's
    ``resourceUri`` aggressively).
    """
    _patch_template_function_resource()
    aliases = [
        (uri, f"Qencode Player (legacy URI {index})")
        for index, uri in enumerate(PLAYER_WIDGET_LEGACY_URIS, start=1)
    ]
    meta = build_widget_meta()
    meta_supported = widget_csp_meta_supported()
    if not meta_supported:
        # Loud on purpose: silent degradation here cost two days of debugging a
        # black HLS player. Not fatal — transcoding must keep working — but the
        # startup log is now the only place this surfaces.
        logger.error(
            "mcp SDK %s predates resource _meta (needs >=1.26): the player "
            "widget CSP (openai/widgetCSP + ui.csp) will NOT be sent, so HLS "
            "and the nested embed cannot work. Reinstall dependencies.",
            mcp_sdk_version(),
        )
    for uri, name in [(PLAYER_WIDGET_URI, "Qencode Player"), *aliases]:
        kwargs: dict = {
            "uri": uri,
            "name": name,
            "title": "Qencode Player",
            "description": (
                "Inline HLS/DASH/MP4 video player widget for previewing "
                "transcoded output directly in the chat."
            ),
            "mime_type": PLAYER_WIDGET_MIME,
            "fn": render_player_widget_html,
        }
        if meta_supported:
            kwargs["meta"] = meta
        mcp.add_resource(_AppUIResource(**kwargs))

    # Any ``ui://widget/qencode-player-<id>.html`` (including yesterday's git
    # SHA) must keep working after a deploy — ChatGPT often still asks for the
    # URI it cached in tools/list. Template covers those without maintaining an
    # infinite legacy list.
    @mcp.resource(
        PLAYER_WIDGET_URI_TEMPLATE,
        name="Qencode Player (versioned)",
        title="Qencode Player",
        description=(
            "Inline HLS/DASH/MP4 video player widget for previewing "
            "transcoded output directly in the chat."
        ),
        mime_type=PLAYER_WIDGET_MIME,
    )
    def _player_widget_any_version(version: str) -> str:  # noqa: ARG001
        return render_player_widget_html()

    templates = getattr(mcp, "_resource_manager", None)
    if templates is not None:
        stored = templates._templates.get(PLAYER_WIDGET_URI_TEMPLATE)
        if stored is not None and hasattr(stored, "model_copy"):
            templates._templates[PLAYER_WIDGET_URI_TEMPLATE] = stored.model_copy(
                update={"meta": meta}
            )
