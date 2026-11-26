"""Public nested player embed used when ChatGPT blocks media-src blob:."""

from __future__ import annotations

import pytest

from qencode_mcp.server.widgets import PLAYER_EMBED_PATH, WIDGET_VERSION
from tests._support.jsonrpc import single_jsonrpc_message
from tests._support.mcp_http import make_asgi_http_client

pytestmark = [pytest.mark.protocol, pytest.mark.asyncio]


async def test_player_embed_is_public_and_allows_blob_media(
    mcp_asgi_app,
    test_config: dict[str, str],
) -> None:
    """GET /player-embed.html needs no bearer token and ships media-src blob:."""
    async with make_asgi_http_client(mcp_asgi_app, test_config["resource_url"]) as http:
        response = await http.get(PLAYER_EMBED_PATH)

    assert response.status_code == 200, response.text
    assert "text/html" in response.headers.get("content-type", "")
    csp = response.headers.get("content-security-policy", "")
    assert "media-src" in csp
    assert "blob:" in csp
    assert "frame-ancestors" in csp
    body = response.text
    assert "qencode-bootstrapper.min.js" in body
    assert "qencode-embed-init" in body
    assert "decodeHashPayload" in body
    assert "qencode-embed-mounted" in body


async def test_player_embed_csp_allows_the_player_to_fetch_its_own_assets(
    mcp_asgi_app,
    test_config: dict[str, str],
) -> None:
    """Fetching directives must allow Qencode player assets, not all HTTPS.

    The bootstrapper pulls a stylesheet and further chunks at runtime from
    Qencode domains. A ``style-src 'unsafe-inline'`` with no origin blocked
    that stylesheet, so the player collapsed to zero height and the embed
    showed a black rectangle with no error in any log.
    """
    async with make_asgi_http_client(mcp_asgi_app, test_config["resource_url"]) as http:
        response = await http.get(PLAYER_EMBED_PATH)

    directives = {
        part.strip().split(" ", 1)[0]: part.strip()
        for part in response.headers["content-security-policy"].split(";")
        if part.strip()
    }
    for name in ("script-src", "style-src", "img-src", "font-src", "connect-src", "media-src"):
        assert "https://player-static.qencode.com" in directives[name], (
            f"{name} must allow the player bootstrapper"
        )
        assert "https://player.qencode.com" in directives[name], (
            f"{name} must allow the player runtime"
        )
        assert "https://player-qa.qencode.com" in directives[name], (
            f"{name} must allow the QA player runtime"
        )
        assert "https://*.media-storage.us-west.qencode.com" in directives[name]
        assert "https://*.media-storage.eu-central.qencode.com" in directives[name]
        assert "https://*.qencode.com" not in directives[name]
        assert "https: " not in directives[name], f"{name} must not allow every HTTPS origin"
    connect = directives["connect-src"]
    assert "https://analytics.qencode.com" in connect
    assert "https://analytics-qa.qencode.com" in connect
    assert "https://analytics-qa.qencode.com" not in directives["script-src"]
    for name in ("connect-src", "media-src", "worker-src"):
        assert "blob:" in directives[name], f"{name} must allow blob: for MSE/HLS"


async def test_player_embed_reports_a_player_that_renders_nothing(
    mcp_asgi_app,
    test_config: dict[str, str],
) -> None:
    """The embed must never fail silently: no pixels means visible text."""
    async with make_asgi_http_client(mcp_asgi_app, test_config["resource_url"]) as http:
        body = (await http.get(PLAYER_EMBED_PATH)).text

    assert "verifyRendered" in body
    assert "Qencode embed loaded, starting player…" in body
    status_css = body.split("#status {", 1)[1].split("}", 1)[0]
    assert "display: none" not in status_css, "status must not start hidden"


async def test_widget_resource_ships_csp_meta_on_the_wire(mcp_client) -> None:
    """``resources/list`` MUST carry the widget CSP ``_meta``.

    Building the dict is not enough: below ``mcp`` 1.26 the resource has no
    ``meta`` field and the SDK drops it silently. The host then applies its own
    default sandbox policy — MP4 plays, but MSE/HLS (``blob:``) and the nested
    embed (``frame-src``) are blocked, with no error surfaced anywhere. That
    exact silent drop shipped once; this test is the wire-level guard.
    """
    from tests._support.protocol import handshake

    await handshake(mcp_client, client_info={"name": "openai-chatgpt", "version": "1"})
    response = await mcp_client.request("resources/list", request_id=91)
    resources = single_jsonrpc_message(response)["result"]["resources"]
    widget = next(r for r in resources if str(r["uri"]).startswith("ui://widget/qencode-player"))

    meta = widget.get("_meta") or {}
    chatgpt = meta.get("openai/widgetCSP") or {}
    assert chatgpt.get("resource_domains"), f"openai/widgetCSP missing from {meta}"
    assert "https://*" not in chatgpt["resource_domains"]
    assert "https://*" not in chatgpt["connect_domains"]
    assert "https://*.qencode.com" not in chatgpt["resource_domains"]
    assert "https://*.qencode.com" not in chatgpt["connect_domains"]
    assert "frame_domains" not in chatgpt, "frame_domains aborts the OpenAI review scan"
    assert chatgpt.get("redirect_domains"), (
        "redirect_domains missing — external HLS open is blocked"
    )
    ui_csp = (meta.get("ui") or {}).get("csp") or {}
    origins = ui_csp.get("resourceDomains") or []
    assert "https://player-static.qencode.com" in origins, (
        f"bootstrapper origin missing from {meta}"
    )
    assert "blob:" in origins, "ui.csp must carry blob: or in-widget MSE cannot play"
    # The same ``blob:`` must NOT reach ChatGPT: a scheme-source in
    # ``openai/widgetCSP`` 424s the whole connector, killing every tool. Origins
    # only (the test RS runs on http, so the check is "is an origin", not https).
    for key, values in chatgpt.items():
        for value in values:
            assert "://" in value, (
                f"openai/widgetCSP.{key} has scheme-source {value!r} — 424s the connector"
            )


async def test_a_stale_widget_uri_still_serves_the_current_html(mcp_client) -> None:
    """Bumping ``WIDGET_VERSION`` must not strand sessions holding the old URI.

    Clients cache the tool's ``resourceUri`` hard, so an open chat keeps asking
    for the id from the previous deploy. The ``{version}`` template answers
    those with the current HTML; without it every version bump turns live
    sessions into "Failed to fetch template".
    """
    from tests._support.protocol import handshake

    await handshake(mcp_client)
    listed = await mcp_client.request("resources/list", request_id=93)
    advertised_uris = {
        content["uri"] for content in single_jsonrpc_message(listed)["result"]["resources"]
    }
    # The template serves versioned cache keys, so do not advertise duplicate
    # copies of the same player metadata for every past widget version.
    assert "ui://widget/qencode-player-v4.html" not in advertised_uris
    assert "ui://widget/qencode-player-v10.html" not in advertised_uris

    for stale_uri in (
        "ui://widget/qencode-player-v4.html",
        "ui://widget/qencode-player-v10.html",
        "ui://widget/qencode-player-v11.html",
        "ui://widget/qencode-player-v12.html",
        "ui://widget/qencode-player-v13.html",
        "ui://widget/qencode-player-v14.html",
        "ui://widget/qencode-player-v15.html",
        "ui://widget/qencode-player-1755500000.html",
    ):
        response = await mcp_client.request(
            "resources/read", {"uri": stale_uri}, request_id=92
        )
        contents = single_jsonrpc_message(response)["result"]["contents"]
        assert WIDGET_VERSION in contents[0]["text"], f"{stale_uri} served no current HTML"


async def test_player_widget_passes_init_via_hash(
    mcp_asgi_app,
    test_config: dict[str, str],
) -> None:
    """Parent widget must not rely only on postMessage (ChatGPT drops it)."""
    from qencode_mcp.server.widgets import render_player_widget_html

    html = render_player_widget_html()
    assert "encodeEmbedPayload" in html
    assert 'EMBED_URL + "#" + encoded' in html
    assert "qencode-embed-mounted" in html
    assert "Loading nested HLS embed" in html
    assert "showNestedFallback" in html
    assert "Open HLS player" in html
