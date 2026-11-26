"""Unit tests for the strict-CSP playback-host allowlist used by open_player."""

from __future__ import annotations

import json

import pytest

from qencode_mcp.server.widgets import (
    PLAYER_EMBED_PATH,
    WIDGET_VERSION,
    build_widget_meta,
    is_strict_playback_host,
    player_embed_response_headers,
    player_embed_url,
    render_player_embed_html,
    render_player_widget_html,
    resource_origin,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "host",
    [
        "cdn.qencode.com",
        "storage-nyc3.qencode.com",
        "storage.qencode.com",
        "stream.qencode.com",
        "player-static.qencode.com",
        "player.qencode.com",
        "player-qa.qencode.com",
        "us-west.s3.qencode.com",
        "eu-central.s3.qencode.com",
        "us-west.s3-qa.qencode.com",
        "eu-central.s3-qa.qencode.com",
        "CDN.QENCODE.COM",  # case-insensitive
        "my-videos.media-storage.us-west.qencode.com",
        "b.media-storage.eu-central.qencode.com",
        "a.b.media-storage.us-west.qencode.com",
    ],
)
def test_qencode_hosts_are_allowed(host: str) -> None:
    assert is_strict_playback_host(host) is True


@pytest.mark.parametrize(
    "host",
    [
        "repo.jellyfin.org",
        "example.com",
        "analytics.qencode.com",
        "analytics-qa.qencode.com",
        "qencode.com.evil.com",  # suffix spoof must not match
        "notqencode.com",
        "bucket.s3.qencode.com",
        "media-storage.us-west.qencode.com",  # apex, no bucket label
        "notmedia-storage.us-west.qencode.com",
        "my-videos.media-storage.ap-southeast.qencode.com",
        "my-videos.media-storage.us-west.qencode.com.evil.com",
        "d123.cloudfront.net",
        "cloudfront.net.evil.com",
        "",
        None,
    ],
)
def test_external_hosts_are_rejected(host: str | None) -> None:
    assert is_strict_playback_host(host) is False


def test_widget_version_is_a_hand_bumped_constant() -> None:
    """The cache key must be stable across restarts, not derived per deploy.

    A per-deploy id changes the ``ui://`` URI and every tool title on each
    restart, which surfaces as noise in the client's tool-permission list.
    """
    from qencode_mcp.server import widgets as w

    assert w.WIDGET_VERSION.isascii() and " " not in w.WIDGET_VERSION
    assert w.PLAYER_WIDGET_URI.endswith(f"{w.WIDGET_VERSION}.html")
    assert not hasattr(w, "resolve_mcp_build_id")
    assert not hasattr(w, "MCP_BUILD")


def test_widget_meta_allows_media_storage_cdn_and_omits_frame_allowlists() -> None:
    """Media Storage CDN is a host wildcard. Iframe allowlists stay omitted."""
    meta = build_widget_meta(embed_origin="https://mcp-qa.example.com")
    chatgpt = meta["openai/widgetCSP"]
    assert chatgpt["connect_domains"] == [
        "https://player-static.qencode.com",
        "https://player.qencode.com",
        "https://player-qa.qencode.com",
        "https://cdn.qencode.com",
        "https://storage.qencode.com",
        "https://storage-nyc3.qencode.com",
        "https://stream.qencode.com",
        "https://us-west.s3.qencode.com",
        "https://eu-central.s3.qencode.com",
        "https://us-west.s3-qa.qencode.com",
        "https://eu-central.s3-qa.qencode.com",
        "https://*.media-storage.us-west.qencode.com",
        "https://*.media-storage.eu-central.qencode.com",
    ]
    assert chatgpt["resource_domains"] == [
        "https://player-static.qencode.com",
        "https://player.qencode.com",
        "https://player-qa.qencode.com",
        "https://cdn.qencode.com",
        "https://storage.qencode.com",
        "https://storage-nyc3.qencode.com",
        "https://stream.qencode.com",
        "https://us-west.s3.qencode.com",
        "https://eu-central.s3.qencode.com",
        "https://us-west.s3-qa.qencode.com",
        "https://eu-central.s3-qa.qencode.com",
        "https://*.media-storage.us-west.qencode.com",
        "https://*.media-storage.eu-central.qencode.com",
    ]
    assert "frame_domains" not in chatgpt
    assert chatgpt["redirect_domains"] == ["https://mcp-qa.example.com"]
    ui_csp = meta["ui"]["csp"]
    assert "https://player-static.qencode.com" in ui_csp["resourceDomains"]
    assert "https://player-qa.qencode.com" in ui_csp["resourceDomains"]
    assert "https://player-qa.qencode.com" in ui_csp["connectDomains"]
    assert "https://analytics-qa.qencode.com" in ui_csp["connectDomains"]
    assert "https://analytics.qencode.com" in ui_csp["connectDomains"]
    assert "https://analytics-qa.qencode.com" not in ui_csp["resourceDomains"]
    assert "https://analytics-qa.qencode.com" not in chatgpt["connect_domains"]
    assert "https://analytics.qencode.com" not in chatgpt["connect_domains"]
    assert "https://*.qencode.com" not in chatgpt["connect_domains"]
    assert "frameDomains" not in ui_csp


def test_chatgpt_csp_arrays_reject_scheme_sources() -> None:
    """A scheme-source in ``openai/widgetCSP`` fails the connector with 424.

    ChatGPT validates these arrays as https origins; ``blob:`` / ``data:``
    take down every tool, not just the player (openai-apps-sdk-examples#109).
    ``blob:`` for MSE belongs only in the nested embed's own HTTP CSP.
    """
    chatgpt = build_widget_meta(embed_origin="https://mcp-qa.example.com")["openai/widgetCSP"]
    for key, values in chatgpt.items():
        for value in values:
            assert value.startswith("https://"), f"openai/widgetCSP.{key} has non-https {value!r}"


def test_player_embed_url_uses_resource_origin() -> None:
    assert player_embed_url() == f"{resource_origin()}{PLAYER_EMBED_PATH}"


def test_widget_html_bakes_embed_url_and_version() -> None:
    html = render_player_widget_html()
    assert WIDGET_VERSION in html
    assert player_embed_url() in html
    assert (
        'async src="https://player-static.qencode.com/release/qencode-bootstrapper.min.js"'
        in html
    )
    assert "mountNestedEmbed" in html
    assert "prefersNestedEmbed" in html
    assert "prefer_nested_embed" in html
    assert "encodeEmbedPayload" in html
    assert "qencode-embed-mounted" in html
    assert "showNestedFallback" in html
    assert "showFormatNote" in html
    assert 'indexOf("connect-src")' in html
    assert "Open HLS player" in html
    assert 'id="fallback"' in html


def test_csp_violation_reports_the_policy_the_host_actually_applied() -> None:
    """A blocked URL alone cannot tell whether ``ui.csp`` was dropped.

    ``originalPolicy`` is the CSP the sandbox enforced. Without it, prod vs QA
    is unreadable: the same ``script-src-elem`` line fits both "allowlist
    poisoned" and "host ignored our meta".
    """
    html = render_player_widget_html()
    assert "originalPolicy" in html
    assert "policy LACKS player-static" in html
    assert "policy has blob:" in html
    assert "describeCsp" in html


def test_template_resource_accepts_mcp_app_mime() -> None:
    """Stale widget URIs go through ResourceTemplate → FunctionResource.

    On mcp<1.27 FunctionResource rejects ``text/html;profile=mcp-app``. Exact
    URIs already used ``_AppUIResource``; the template must too, or prod dies
    with ``Error creating resource from template`` while QA (current URI) plays.
    """
    from mcp.server.mcpserver.resources import templates as resource_templates

    from qencode_mcp.server.widgets import (
        PLAYER_WIDGET_MIME,
        _AppUIResource,
        _patch_template_function_resource,
    )

    _patch_template_function_resource()
    assert resource_templates.FunctionResource is _AppUIResource
    resource_templates.FunctionResource(
        uri="ui://widget/qencode-player-v12.html",  # type: ignore[arg-type]
        name="Qencode Player",
        mime_type=PLAYER_WIDGET_MIME,
        fn=lambda: "<html></html>",
    )


def test_size_is_reported_in_the_flat_shape_hosts_actually_read() -> None:
    """``{width, height}`` must be sent, not only the nested ``dimensions``.

    Claude reads the flat payload; wrapping it made the host fall back to a
    default height and crop the video. Both shapes go out, since other hosts
    follow the newer spec revision.
    """
    html = render_player_widget_html()
    report = html.split("function reportSize()", 1)[1].split("\n    }", 1)[0]
    assert "{ width: w, height: h }" in report, "flat size payload missing"
    assert "dimensions:" in report, "newer nested payload missing"
    assert report.index("{ width: w, height: h }") < report.index("dimensions:")


def test_note_only_card_reports_the_status_line_not_the_iframe() -> None:
    """A two-line refusal must not keep the host's default player height.

    ``document.scrollHeight`` equals the iframe viewport once the host has
    opened it at 16:9. Echoing that back leaves the sentence on a black
    player-sized canvas.
    """
    html = render_player_widget_html()
    assert "note-only" in html
    report = html.split("function reportSize()", 1)[1].split("\n    }", 1)[0]
    note_branch, video_branch = report.split("if (noteOnly)", 1)[1].split("else {", 1)
    assert "scrollHeight" not in note_branch
    assert "scrollHeight" in video_branch
    show = html.split("function showFormatNote", 1)[1].split("function start", 1)[0]
    assert 'classList.add("note-only")' in show


def test_media_error_probes_whether_the_source_is_still_there() -> None:
    """An expired link and a bad codec both read as "source not supported".

    Outputs with no destination sit in a 24-hour temp bucket, so a dead URL is
    the likelier cause. 401/403/404 shows the QCD-4775 card; any other bad
    status still reports the HTTP code in the diagnostic.
    """
    html = render_player_widget_html()
    assert "probeSource" in html
    assert "source returned HTTP " in html
    assert "r.status === 401 || r.status === 403 || r.status === 404" in html


def test_status_bar_does_not_overlay_or_shrink_the_video() -> None:
    """The status line must sit above the player, not on top of it.

    As an absolute overlay it covered the top of the picture and, being out of
    flow, never reached the reported height — so the host sized the iframe
    short and `overflow: hidden` cropped the video.
    """
    html = render_player_widget_html()
    status_css = html.split("#status {", 1)[1].split("}", 1)[0]
    assert "position: absolute" not in status_css
    assert "z-index" not in status_css
    body = html.split("<body>", 1)[1]
    assert body.index('id="status"') < body.index('id="qencode-player"'), (
        "status must precede the player so it stacks above it"
    )
    assert "stacked" in html, "reported height must include the visible children"


def test_media_error_diagnostic_says_whether_mse_was_used() -> None:
    """"Media error 4" alone is unreadable — it must name the engine path.

    A dead URL and an HLS engine that never started both surface as code 4; only
    the difference between a ``blob:`` source and the raw playlist tells them
    apart. Violations muted as cosmetic must also resurface here, since one of
    them (``script-src -> eval``, needed by hls.js) can be the actual cause.
    """
    html = render_player_widget_html()
    assert "suppressedViolations" in html
    assert "muted CSP: " in html
    assert "no MSE" in html and "MSE attached" in html


def test_strict_csp_carries_blob_for_in_widget_mse() -> None:
    """Claude/Cursor block ``frame-src``, so in-widget MSE is the only HLS path.

    MSE hands the <video> a ``blob:`` MediaSource URL and hls.js builds its
    worker from one, so both directives need the scheme — there is no https-only
    way to play HLS in the widget. The bootstrapper origin must survive
    alongside it: if the host does drop the allowlist over the scheme-source,
    the widget reports ``policy LACKS player-static``.
    """
    csp = build_widget_meta(embed_origin="https://mcp-qa.example.com")["ui"]["csp"]
    assert "blob:" in csp["resourceDomains"]
    assert "blob:" in csp["connectDomains"]
    assert "https://player-static.qencode.com" in csp["resourceDomains"]
    assert "https://player-static.qencode.com" in csp["connectDomains"]


def test_widget_recovers_in_widget_when_the_nested_frame_is_blocked() -> None:
    """A blocked iframe must fall back to in-widget MSE, not to a dead end.

    Hosts that block ``frame-src`` grant ``blob:`` to the widget itself, so
    stranding them on the external-open button throws away playback that works.
    """
    html = render_player_widget_html()
    assert "recoverToInWidget" in html
    fail_nested = html.split("function failNested(", 1)[1].split("}", 1)[0]
    assert "recoverToInWidget" in fail_nested, "failNested must retry in-widget"
    assert "nestedEmbedBlocked" in html, "recovery must not ping-pong back to the embed"


def test_widget_boot_line_is_visible_without_javascript() -> None:
    """An all-black widget must be impossible: the boot line is static HTML.

    It has to be on screen even when the script never runs, otherwise a broken
    widget looks exactly like a working one that is still loading.
    """
    html = render_player_widget_html()
    assert "Loading Qencode player…" in html
    status_css = html.split("#status {", 1)[1].split("}", 1)[0]
    assert "display: none" not in status_css, "boot line must not start hidden"


def test_widget_meta_sets_openai_widget_domain_but_not_ui_domain() -> None:
    """ChatGPT scopes the sandbox origin from ``openai/widgetDomain``.

    Without it the host applies no widget CSP at all. ``ui.domain`` must stay absent:
    Claude derives that value and rejects a server-supplied one.
    """
    meta = build_widget_meta(embed_origin="https://mcp-qa.example.com")
    assert meta["openai/widgetDomain"], "openai/widgetDomain missing"
    assert "://" not in meta["openai/widgetDomain"], "widgetDomain must be a bare host"
    assert "domain" not in meta["ui"], "ui.domain must stay absent for Claude"


def test_source_needs_nested_mse_embed() -> None:
    from qencode_mcp.server.tools import _source_needs_nested_mse_embed

    assert _source_needs_nested_mse_embed("https://cdn.qencode.com/a.m3u8", None) is True
    assert (
        _source_needs_nested_mse_embed(
            "https://cdn.qencode.com/a", "application/x-mpegURL"
        )
        is True
    )
    assert _source_needs_nested_mse_embed("https://cdn.qencode.com/a.mp4", None) is False
    assert (
        _source_needs_nested_mse_embed("https://cdn.qencode.com/a.mp4", "video/mp4")
        is False
    )


@pytest.mark.parametrize(
    ("source_url", "source_type"),
    [
        ("https://eu-central.s3.qencode.com/b/master.m3u8?X-Amz-Signature=dead", None),
        (
            "https://eu-central.s3.qencode.com/b/master.m3u8"
            "?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Expires=600",
            None,
        ),
        ("https://eu-central.s3.qencode.com/b/m.mpd?X-Amz-Credential=k%2F20260819", None),
        ("https://eu-central.s3.qencode.com/b/m?Signature=abc", "application/x-mpegURL"),
        ("https://eu-central.s3.qencode.com/b/m?AWSAccessKeyId=k", "application/dash+xml"),
    ],
)
def test_presigned_manifests_are_rejected(source_url: str, source_type: str | None) -> None:
    """A signature covers one object; a manifest's relative children 403.

    Left through, this is the worst possible failure: the playlist itself loads,
    so the player shows a spinner forever with nothing in any log.
    """
    from qencode_mcp.server.tools import _require_self_contained_manifest

    with pytest.raises(ValueError, match=r"PRESIGNED manifest"):
        _require_self_contained_manifest(source_url, source_type)


@pytest.mark.parametrize(
    ("source_url", "source_type"),
    [
        # Public manifests — relative segments resolve to public URLs.
        ("https://b.media-storage.eu-central.qencode.com/hls/master.m3u8", None),
        ("https://cdn.qencode.com/a.mpd", None),
        ("https://cdn.qencode.com/a?v=2", "application/x-mpegURL"),
        # Progressive files: one object, so a signature is fine.
        ("https://eu-central.s3.qencode.com/b/a.mp4?X-Amz-Signature=dead", None),
        ("https://cdn.qencode.com/a.webm", "video/webm"),
    ],
)
def test_public_manifests_and_signed_progressive_files_pass(
    source_url: str, source_type: str | None
) -> None:
    from qencode_mcp.server.tools import _require_self_contained_manifest

    _require_self_contained_manifest(source_url, source_type)


@pytest.mark.parametrize(
    ("source_url", "source_type"),
    [
        ("https://storage-nyc3.qencode.com/tok/repack/1/out.mov", None),
        ("https://cdn.qencode.com/clip.MOV", None),
        ("https://cdn.qencode.com/clip.qt", None),
        ("https://cdn.qencode.com/clip.mov?download=1", None),
        ("https://cdn.qencode.com/clip.mp4", "video/quicktime"),
        (
            "https://cdn.qencode.com/clip.mp4",
            "video/quicktime; codecs=\"avc1.42E01E, mp4a.40.2\"",
        ),
    ],
)
def test_quicktime_sources_are_rejected(source_url: str, source_type: str | None) -> None:
    from qencode_mcp.server.tools import _require_web_playable_container

    with pytest.raises(ValueError, match=r"QuickTime / \.mov"):
        _require_web_playable_container(source_url, source_type)


@pytest.mark.parametrize(
    ("source_url", "source_type"),
    [
        ("https://cdn.qencode.com/out.mp4", None),
        ("https://cdn.qencode.com/out.webm", "video/webm"),
        ("https://cdn.qencode.com/master.m3u8", None),
        ("https://cdn.qencode.com/movie.mp4", "video/mp4"),
        # Must not treat ".movie" or ".mov" in a query as QuickTime.
        ("https://cdn.qencode.com/clip.mp4?name=file.mov", None),
    ],
)
def test_non_quicktime_sources_pass_container_check(
    source_url: str, source_type: str | None
) -> None:
    from qencode_mcp.server.tools import _require_web_playable_container

    _require_web_playable_container(source_url, source_type)


def test_embed_html_and_csp_allow_blob_media() -> None:
    html = render_player_embed_html()
    assert "qencode-bootstrapper.min.js" in html
    assert "qencode-embed-init" in html
    headers = player_embed_response_headers()
    csp = headers["Content-Security-Policy"]
    assert "media-src" in csp and "blob:" in csp
    assert "media-src https://player-static.qencode.com https://player.qencode.com" in csp
    assert "https://*.qencode.com" not in csp
    assert "media-src https: " not in csp
    assert "frame-ancestors *" in csp
    assert headers["X-Content-Type-Options"] == "nosniff"


@pytest.mark.parametrize(
    ("url", "kind"),
    [
        ("https://us-west.s3.qencode.com/b/a.mp4?X-Amz-Signature=x", "presigned"),
        ("https://storage-nyc3.qencode.com/tok/a.mp4", "temp"),
        ("https://storage.qencode.com/tok/a.mp4", "gone"),
        ("https://cdn.qencode.com/a.mp4", "gone"),
    ],
)
def test_classify_unavailable_playback(url: str, kind: str) -> None:
    from qencode_mcp.server.tools import classify_unavailable_playback

    assert classify_unavailable_playback(url) == kind


def test_widget_turns_a_dead_link_into_the_note_card() -> None:
    """QCD-4775: the widget's own probe shows the card, not the red bar."""
    from qencode_mcp.server.widgets import PLAYER_UNAVAILABLE, player_unavailable_note

    html = render_player_widget_html()
    assert "__LINK_MESSAGES_JSON__" not in html
    for kind, msg in PLAYER_UNAVAILABLE.items():
        assert json.dumps(msg["title"]) in html
        assert player_unavailable_note(kind).startswith(msg["title"])
    assert "showLinkInvalid(classifyGoneUrl(url))" in html
    assert "the link is gone" not in html
    assert player_unavailable_note("nonsense") == player_unavailable_note("gone")


def test_embed_validates_input_against_the_open_player_allowlist() -> None:
    """QCD-5453: the public embed checks its untrusted hash / postMessage input.

    The host lists are baked in from the same constants ``open_player`` uses,
    so a host the tool accepts can never be refused by the embed (or vice
    versa). A caller-supplied ``env`` is ignored in favour of the server's.
    """

    from qencode_mcp.config import config
    from qencode_mcp.server.widgets import STRICT_PLAYBACK_HOSTS

    html = render_player_embed_html()
    assert "__PLAYBACK_HOSTS_JSON__" not in html
    assert f"var PLAYBACK_HOSTS = {json.dumps(list(STRICT_PLAYBACK_HOSTS))};" in html
    assert '".media-storage.us-west.qencode.com"' in html
    assert '".media-storage.eu-central.qencode.com"' in html
    assert f"var PLAYER_ENV = {json.dumps(config.QENCODE_PLAYER_ENV or 'prod')};" in html
    assert "env: PLAYER_ENV" in html
    assert "payload.env" not in html
    assert "cleanPayload(raw)" in html
    assert 'u.protocol !== "https:"' in html
    assert "MAX_TITLE = 200" in html
    # Init messages are accepted only from the widget that framed the page.
    assert "ev.source !== window.parent" in html


@pytest.mark.asyncio
async def test_open_player_non_https_source_returns_note() -> None:
    from qencode_mcp.server.tool_output_schemas import TOOL_OUTPUT_SCHEMAS
    from qencode_mcp.server.tools import open_player
    from tests._support.output_validation import assert_result_matches_output_schema
    from tests._support.tool_context import tool_auth_context

    async with tool_auth_context():
        result = await open_player("0123456789abcdef0123456789abcdef")
    assert result["license_key"] is None
    assert result["prefer_nested_embed"] is False
    assert "https://" in result["client_note"]
    assert_result_matches_output_schema(
        result, TOOL_OUTPUT_SCHEMAS["open_player"], label="open_player"
    )


@pytest.mark.asyncio
async def test_open_player_bad_poster_is_dropped_and_video_plays() -> None:
    from qencode_mcp.server.tools import open_player
    from tests._support.tool_context import tool_auth_context

    source = "https://mcp-test-bucket.media-storage.eu-central.qencode.com/flower.mp4"
    async with tool_auth_context():
        result = await open_player(source, poster_url="http://example.com/poster.jpg")
    assert result.get("client_note") in (None, ""), result
    assert result["source_url"] == source
    assert result["poster_url"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["", "   ", None])
async def test_open_player_empty_source_returns_note(source) -> None:
    """No usable source still gives a card with the reason, not an MCP error."""
    from qencode_mcp.server.tools import open_player
    from tests._support.tool_context import tool_auth_context

    async with tool_auth_context():
        result = await open_player(source)
    assert result["license_key"] is None
    assert "non-empty https://" in result["client_note"]


def test_player_widget_shows_note_without_source_url() -> None:
    """An empty-source refusal has no ``source_url``; the widget must still
    accept it so ``showFormatNote`` renders the reason (QCD-5238)."""
    html = render_player_widget_html()
    gate = html.split("function hasPayload", 1)[1].split("}", 1)[0]
    assert "out.client_note" in gate
    extract = html.split("function extractOutput", 1)[1].split("function ", 1)[0]
    assert "hasPayload(params.structuredContent)" in extract
    remember = html.split("function remember", 1)[1].split("function ", 1)[0]
    assert "hasPayload(out)" in remember
    assert "!out.source_url" not in remember
