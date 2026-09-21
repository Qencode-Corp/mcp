"""Unit tests for the jobs-list MCP Apps widget HTML / meta."""

from __future__ import annotations

import pytest

from qencode_mcp.server.jobs_widget import (
    JOBS_WIDGET_URI,
    JOBS_WIDGET_VERSION,
    build_jobs_widget_meta,
    render_jobs_widget_html,
)

pytestmark = pytest.mark.unit


def test_jobs_widget_version_is_a_hand_bumped_constant() -> None:
    assert JOBS_WIDGET_VERSION.isascii() and " " not in JOBS_WIDGET_VERSION
    assert JOBS_WIDGET_URI.endswith(f"{JOBS_WIDGET_VERSION}.html")


def test_jobs_widget_meta_sets_domain_without_scheme_sources() -> None:
    meta = build_jobs_widget_meta()
    assert "openai/widgetDomain" in meta
    assert "ui" not in meta or "domain" not in (meta.get("ui") or {})
    assert "openai/widgetCSP" not in meta


def test_jobs_widget_html_is_self_contained_and_escapes() -> None:
    html = render_jobs_widget_html()
    assert JOBS_WIDGET_VERSION in html
    assert "ui/initialize" in html
    assert "sendPrompt" in html
    assert "escapeHtml" in html
    assert "qencode_untrusted" in html
    assert "Transcoding jobs" in html
    # No Tabler CDN / webfont — CSP must not depend on a third-party origin.
    assert "tabler" not in html.lower()
    assert "ti ti-" not in html
    # Data comes from the tool result, not a baked-in demo list.
    assert "f2dacfa0" not in html
    assert 'data-refresh' in html
    assert '["Expires", j.expire]' in html
    assert "Source length" in html
    assert "Total size" in html
    assert "function copyJobId" in html
    assert "if (copyFallback(value))" in html
    assert "data-copy-icon" in html
    assert "data-jobid" not in html
    assert "function outputTile" in html
    assert "KIND_ICONS" in html
    assert "data-portal" in html
    assert "qj-portal" in html
    assert 'aria-label="Open output URL"' in html
    assert "View in portal" in html
    assert "Loading jobs…" in html
    assert "var loaded = false" in html
    assert "Open in portal" not in html
    assert ">Portal</a>" not in html
    assert "Processing time" not in html
    assert "Created" not in html
    assert "tools/call" in html
    assert "callTool" in html
    assert "refresh_jobs" in html
    assert 'REFRESH_TOOL = "refresh_jobs"' in html
    assert "function scheduleAutoRefresh" in html
    assert "refreshJobs(\"auto\")" in html
    assert "AUTO_MS = 5000" in html
    assert "visibilitychange" in html
    assert 'id="qj-live"' in html
    assert "function syncLiveBadge" in html
    assert "</span>Live" in html
    assert "overflow: hidden" in html
    assert "function flushSize" in html
    assert 'document.querySelector(".qj-card")' in html
    assert "SIZE_PAD = 8" in html
    assert "function isCursorHost" in html
    assert "isCursorHost() ? SIZE_PAD : 0" in html
    assert "document.documentElement.style.height" in html
    assert 'style.height = contentH + "px"' in html
    assert "function syncListScroll" in html
    assert "qj-can-scroll" in html
    assert "#qj-list { overflow: visible; }" in html
    assert "#qj-list.qj-can-scroll" in html
    assert 'style="max-height:520px;overflow-y:auto;"' not in html
    assert "scrollbar-width: none" in html
    assert "notifyIntrinsicHeight(h)" in html
    assert "ro.observe(document.documentElement)" not in html
    assert "qj-live-dot" in html
    assert "btn.hidden = !!on" in html
    assert "data-live-icon" not in html
    # ChatGPT remount / stale toolOutput: freeze terminal rows + persist.
    assert "function mergeJobs" in html
    assert "function persistState" in html
    assert "setWidgetState" in html
    assert "function bootFromHost" in html
    assert "function collectBootTokens" in html
    assert 'refreshJobs("boot")' in html
    assert "hostOutputLocked" in html
    assert 'var TERMINAL = ["completed","error"]' in html
    assert "isTerminal(prev.status) && !isTerminal(j.status)" in html
    # The QCD-4790 measurement strip was temporary — it must not ship.
    assert "qj-diag" not in html
    assert "paintDiag" not in html


def test_unwedge_host_frame_matches_the_player_copy() -> None:
    """QCD-4790: Grok's sandbox proxy leaves our frame `display: inline`."""
    from qencode_mcp.server.widgets import render_player_widget_html

    jobs = render_jobs_widget_html()
    assert "function unwedgeHostFrame" in jobs
    assert "window.frameElement" in jobs
    assert 'el.style.display = "block"' in jobs
    # Both guards must stay: null frameElement on isolating hosts, and a
    # computed style that is still inline. Without them this would rewrite
    # host DOM on ChatGPT / Claude / Cursor too.
    assert 'display.indexOf("inline") === 0' in jobs
    assert "unwedgeHostFrame();" in jobs

    def body(html: str) -> str:
        chunk = html.split("function unwedgeHostFrame", 1)[1].split("function ", 1)[0]
        return " ".join(chunk.split())  # the two templates differ in indent only

    assert body(jobs) == body(render_player_widget_html())
