"""MCPServer application setup: auth, transport security, resource registration, run()."""

from __future__ import annotations

import json
import logging
import urllib.parse
from typing import Any

from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser, RequireAuthMiddleware
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.resources import FunctionResource
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.routing import Route
from starlette.types import Send

from .. import docs as docs_module
from ..auth import (
    INSUFFICIENT_SCOPE,
    MISSING_TOKEN,
    AuthFailure,
    QencodeTokenVerifier,
    take_auth_failure,
)
from ..bridge import public_jwk
from ..config import config
from ..dos import install_dos_limits
from ..errors import QencodeAPIError
from ..usage.auth_log import record_auth_rejection
from ..usage.instrument import install_usage_instrumentation
from .instructions import SERVER_INSTRUCTIONS

logger = logging.getLogger(__name__)

# Scopes MCP clients should request at /oauth/authorize (consent screen + refresh/id_token).
# Published via PRM and the WWW-Authenticate ``scope`` hint (MCP spec priority #1).
OAUTH_SCOPES_SUPPORTED = [
    "openid",
    "profile",
    "email",
    "offline_access",
    "transcoding:read",
    "transcoding:write",
]
# Scopes the RS enforces on access tokens at the transport layer.
OAUTH_SCOPES_REQUIRED = ["transcoding:read", "transcoding:write"]

_auth_settings = AuthSettings(
    issuer_url=config.AS_ISSUER,
    resource_server_url=config.RESOURCE_URL,
    required_scopes=OAUTH_SCOPES_REQUIRED,
)


class QencodeRequireAuthMiddleware(RequireAuthMiddleware):
    """RequireAuthMiddleware that advertises the full authorize scope list on 401/403."""

    def __init__(
        self,
        app: object,
        required_scopes: list[str],
        resource_metadata_url: AnyHttpUrl | None,
        *,
        authorize_scopes: list[str],
    ) -> None:
        super().__init__(app, required_scopes, resource_metadata_url)
        self._authorize_scopes = authorize_scopes

    async def __call__(self, scope: Any, receive: Any, send: Send) -> None:
        auth_user = scope.get("user")
        if not isinstance(auth_user, AuthenticatedUser):
            # No Authorization header never reaches the verifier, so the
            # context var stays empty and the reason is "missing token".
            failure = take_auth_failure() or AuthFailure(reason=MISSING_TOKEN)
            record_auth_rejection(scope, failure)
            await self._send_auth_error(
                send,
                status_code=401,
                error="invalid_token",
                description="Authentication required",
            )
            return

        auth_credentials = scope.get("auth")
        for required_scope in self.required_scopes:
            if auth_credentials is None or required_scope not in auth_credentials.scopes:
                token = auth_user.access_token
                record_auth_rejection(
                    scope,
                    AuthFailure(
                        reason=INSUFFICIENT_SCOPE,
                        user_sub=getattr(token, "sub", "") or "",
                        client_id=getattr(token, "client_id", "") or "",
                        project_id=getattr(token, "qencode_project_id", "") or "",
                        scope_required=required_scope,
                    ),
                )
                await self._send_auth_error(
                    send,
                    status_code=403,
                    error="insufficient_scope",
                    description=f"Required scope: {required_scope}",
                )
                return

        take_auth_failure()
        await self.app(scope, receive, send)

    async def _send_auth_error(
        self,
        send: Send,
        status_code: int,
        error: str,
        description: str,
    ) -> None:
        www_auth_parts = [f'error="{error}"', f'error_description="{description}"']
        if self.resource_metadata_url:
            www_auth_parts.append(f'resource_metadata="{self.resource_metadata_url}"')
        if self._authorize_scopes:
            www_auth_parts.append(f'scope="{" ".join(self._authorize_scopes)}"')
        www_authenticate = f"Bearer {', '.join(www_auth_parts)}"

        body = {"error": error, "error_description": description}
        body_bytes = json.dumps(body).encode()

        await send(
            {
                "type": "http.response.start",
                "status": status_code,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body_bytes)).encode()),
                    (b"www-authenticate", www_authenticate.encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body_bytes})


_parsed_resource = urllib.parse.urlparse(config.RESOURCE_URL)
_resource_host = _parsed_resource.hostname or ""
_resource_netloc = _parsed_resource.netloc or _resource_host
_allowed_hosts = list(
    dict.fromkeys(
        host
        for host in (
            _resource_host,
            _resource_netloc,
            f"{_resource_host}:443",
            f"{_resource_host}:*",
            "127.0.0.1",
            "127.0.0.1:*",
            "localhost",
            "localhost:*",
        )
        if host
    )
)
_transport_security = TransportSecuritySettings(
    allowed_hosts=_allowed_hosts,
    allowed_origins=[config.RESOURCE_URL.rstrip("/")],
)


# ``stateless_http`` / ``json_response`` live on ``streamable_http_app()`` /
# ``run()`` in mcp 2.x, not on the constructor. Defaults there are the
# opposite of what we need (stateful SSE), so every call site must pass
# :func:`streamable_http_kwargs` — wrapping ``streamable_http_app`` without
# forwarding ``*args, **kwargs`` silently reverts us to stateful.
#
# Why stateless: an in-memory ``mcp-session-id`` dies on every deploy (404
# "Session not found") and Claude Desktop's Connectors page never echoes it.
# Observed on stage against the stateful default: 6 re-initializations in
# 20 s, the full tool list delivered every time, page still "no tools
# available". Nothing is given up — no tool reports progress and the server
# sends no notifications.
MCP_HTTP_PATH = "/mcp"

mcp = MCPServer(
    "qencode",
    instructions=SERVER_INSTRUCTIONS,
    auth=_auth_settings,
    token_verifier=QencodeTokenVerifier(),
)
# Compatibility shim: helpers and unit tests still call ``mcp.get_context()``.
from .request_context import get_context as _get_request_context  # noqa: E402

mcp.get_context = _get_request_context  # type: ignore[method-assign]


def streamable_http_kwargs() -> dict[str, Any]:
    """Transport flags every ``streamable_http_app`` / ``run`` call must pass."""
    return {
        "streamable_http_path": MCP_HTTP_PATH,
        "json_response": True,
        "stateless_http": True,
        "transport_security": _transport_security,
        "host": config.HTTP_HOST,
    }


def reset_http_session(mcp_instance: MCPServer | None = None) -> None:
    """Drop the cached StreamableHTTP session manager (one-shot per ASGI app)."""
    instance = mcp_instance if mcp_instance is not None else mcp
    instance._lowlevel_server._session_manager = None


def build_http_app(mcp_instance: MCPServer | None = None):
    """Build the production streamable-HTTP Starlette app with our transport flags."""
    instance = mcp_instance if mcp_instance is not None else mcp
    return instance.streamable_http_app(**streamable_http_kwargs())


def _install_oauth_client_hints(mcp_instance: MCPServer) -> None:
    """Publish full authorize scopes for MCP OAuth discovery.

    MCPServer maps ``AuthSettings.required_scopes`` to both PRM ``scopes_supported``
    and ``RequireAuthMiddleware``. OIDC/offline scopes belong in authorize requests
    but are not always present on access-token ``scope`` claims, so we override PRM
    and 401/403 ``WWW-Authenticate`` separately. Some clients (e.g. Claude) only
    honor resource scopes from PRM but do pick up the ``scope`` WWW-Authenticate hint.
    """
    if getattr(mcp_instance, "_qencode_oauth_hints_installed", False):
        return

    from mcp.server.auth.routes import build_resource_metadata_url, create_protected_resource_routes

    original = mcp_instance.streamable_http_app
    issuer_url = AnyHttpUrl(config.AS_ISSUER)
    mcp_path = MCP_HTTP_PATH

    # Canonical resource identifier = the full MCP endpoint URL clients connect to
    # (e.g. https://mcp-qa.qencode.com/mcp), NOT the bare host. RFC 9728 clients such
    # as Gemini CLI require the PRM ``resource`` to exactly equal the URL they hit, and
    # they derive that indicator from the configured ``…/mcp`` httpUrl without override.
    # We intentionally keep ``config.RESOURCE_URL`` (bare host) as the JWT ``aud``
    # validator in auth.py — the AS still mints tokens with ``aud`` = bare host, so the
    # PRM resource and the token audience are decoupled on purpose.
    canonical_resource = config.RESOURCE_URL.rstrip("/") + mcp_path
    resource_url = AnyHttpUrl(canonical_resource)
    resource_metadata_url = build_resource_metadata_url(resource_url)

    # Publish PRM at both the path-scoped well-known location (RFC 9728 §3.1 for an MCP
    # endpoint mounted at ``/mcp``) and the bare ``/.well-known/oauth-protected-resource``
    # path, so clients that probe either location get the same canonical resource value.
    bare_prm_path = urllib.parse.urlparse(
        str(build_resource_metadata_url(AnyHttpUrl(config.RESOURCE_URL)))
    ).path
    scoped_prm_path = urllib.parse.urlparse(str(resource_metadata_url)).path
    prm_paths = list(dict.fromkeys([scoped_prm_path, bare_prm_path]))

    def streamable_http_app_with_oauth_hints(*args, **kwargs):
        app = original(*args, **kwargs)
        router = app.router
        router.routes = [
            route
            for route in router.routes
            if not (isinstance(route, Route) and route.path in prm_paths)
        ]
        base_prm_route = create_protected_resource_routes(
            resource_url=resource_url,
            authorization_servers=[issuer_url],
            scopes_supported=OAUTH_SCOPES_SUPPORTED,
        )[0]
        prm_routes = [
            Route(path, endpoint=base_prm_route.endpoint, methods=list(base_prm_route.methods))
            for path in prm_paths
        ]
        router.routes = prm_routes + list(router.routes)

        for index, route in enumerate(router.routes):
            if not isinstance(route, Route) or route.path != mcp_path:
                continue
            endpoint = route.endpoint
            if not isinstance(endpoint, RequireAuthMiddleware):
                continue
            router.routes[index] = Route(
                route.path,
                endpoint=QencodeRequireAuthMiddleware(
                    endpoint.app,
                    list(endpoint.required_scopes),
                    resource_metadata_url,
                    authorize_scopes=OAUTH_SCOPES_SUPPORTED,
                ),
                methods=route.methods,
            )
            break

        return app

    mcp_instance.streamable_http_app = streamable_http_app_with_oauth_hints
    mcp_instance._qencode_oauth_hints_installed = True  # type: ignore[attr-defined]


_install_oauth_client_hints(mcp)

# QCD-4520: per-invocation usage analytics. Re-registers the call-tool handler
# (a single choke point) and splices an emitter start/flush onto the app
# lifespan. MUST run before install_dos_limits: it operates on the Starlette
# app (setting router.lifespan_context), whereas the DoS layer then wraps that
# app in a non-Starlette ASGI middleware. No-op end to end when tracking is off.
install_usage_instrumentation(mcp)

# L5/MCP10: wrap every ASGI app MCPServer produces with a request-size cap.
# Patched on the instance because MCPServer exposes no middleware hook and
# both production run() and the mcp_asgi_app test fixture go through
# streamable_http_app() — one patch point covers both.
install_dos_limits(mcp)


def _register_resources() -> None:
    """Programmatically register every entry in docs.RESOURCES as an MCP resource.

    We bind the entry into a default-arg lambda so each closure captures its
    own DocEntry — Python's late-binding would otherwise reuse the last one.
    """
    for entry in docs_module.list_all():
        mime = "application/json" if entry.path.suffix == ".json" else "text/markdown"
        mcp.add_resource(
            FunctionResource(
                uri=entry.uri,
                name=entry.title,
                description=entry.summary,
                mime_type=mime,
                fn=(lambda e=entry: e.read()),
            )
        )


_register_resources()

# MCP Apps UI components: inline player + jobs-list widgets (ui:// resources).
from .jobs_widget import register_jobs_widget  # noqa: E402
from .widgets import (  # noqa: E402
    PLAYER_EMBED_PATH,
    PLAYER_WIDGET_MIME,
    build_widget_meta,
    player_embed_response_headers,
    register_player_widget,
    render_player_embed_html,
)

REVIEW_PLAYER_MINIMAL_WIDGET_URI = "ui://widget/qencode-player-review-placeholder.html"
REVIEW_PLAYER_MINIMAL_CSP_WIDGET_URI = "ui://widget/qencode-player-review-minimal-csp.html"
REVIEW_PLAYER_MINIMAL_CSP_NO_FRAME_WIDGET_URI = (
    "ui://widget/qencode-player-review-minimal-csp-no-frame.html"
)
REVIEW_PLAYER_MINIMAL_CSP_REDIRECT_ONLY_WIDGET_URI = (
    "ui://widget/qencode-player-review-minimal-csp-redirect-only.html"
)
REVIEW_PLAYER_MINIMAL_CSP_OPENAI_FRAME_ONLY_WIDGET_URI = (
    "ui://widget/qencode-player-review-minimal-csp-openai-frame-only.html"
)
REVIEW_PLAYER_MINIMAL_CSP_UI_FRAME_ONLY_WIDGET_URI = (
    "ui://widget/qencode-player-review-minimal-csp-ui-frame-only.html"
)
_REVIEW_PLAYER_MINIMAL_WIDGET_HTML = """\
<!doctype html>
<html>
<head><meta charset="utf-8"><title>Qencode player review placeholder</title></head>
<body><p>Qencode player review placeholder.</p></body>
</html>
"""


def _register_review_player_minimal_widget(*, uri: str, meta: dict | None = None) -> None:
    """Register a static MCP Apps resource for the UI-review isolation test."""
    mcp.add_resource(
        FunctionResource(
            uri=uri,
            name="Qencode Player review placeholder",
            description="Static placeholder used only for a QA widget review diagnostic.",
            mime_type=PLAYER_WIDGET_MIME,
            fn=lambda: _REVIEW_PLAYER_MINIMAL_WIDGET_HTML,
            meta=meta,
        )
    )


def _build_review_widget_meta_without_frames() -> dict:
    """Return production player metadata without nested-frame declarations."""
    meta = build_widget_meta()
    chatgpt_csp = meta["openai/widgetCSP"]
    chatgpt_csp.pop("frame_domains", None)
    chatgpt_csp.pop("redirect_domains", None)
    meta["ui"]["csp"].pop("frameDomains", None)
    return meta


def _build_review_widget_meta_with_redirect_only() -> dict:
    """Return production metadata with redirect but no iframe declarations."""
    meta = build_widget_meta()
    meta["openai/widgetCSP"].pop("frame_domains", None)
    meta["ui"]["csp"].pop("frameDomains", None)
    return meta


def _build_review_widget_meta_with_openai_frame_only() -> dict:
    """Return metadata with only OpenAI's iframe declaration restored."""
    meta = build_widget_meta()
    meta["openai/widgetCSP"]["frame_domains"] = list(
        meta["openai/widgetCSP"].get("redirect_domains") or []
    )
    meta["ui"]["csp"].pop("frameDomains", None)
    return meta


def _build_review_widget_meta_with_ui_frame_only() -> dict:
    """Return metadata with only the standard iframe declaration restored."""
    meta = build_widget_meta()
    chatgpt_csp = meta["openai/widgetCSP"]
    origins = list(chatgpt_csp.pop("redirect_domains", []) or [])
    chatgpt_csp.pop("frame_domains", None)
    meta["ui"]["csp"]["frameDomains"] = origins
    return meta


if config.MCP_REVIEW_HIDE_PLAYER:
    logger.warning(
        "MCP_REVIEW_HIDE_PLAYER is enabled: omitting player ui:// resources from discovery"
    )
elif config.MCP_REVIEW_PLAYER_TOOL_ONLY:
    logger.warning(
        "MCP_REVIEW_PLAYER_TOOL_ONLY is enabled: omitting player ui:// resources "
        "while retaining open_player"
    )
elif config.MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_UI_FRAME_ONLY:
    logger.warning(
        "MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_UI_FRAME_ONLY is enabled: exposing "
        "production CSP origins with only the standard nested-frame declaration"
    )
    _register_review_player_minimal_widget(
        uri=REVIEW_PLAYER_MINIMAL_CSP_UI_FRAME_ONLY_WIDGET_URI,
        meta=_build_review_widget_meta_with_ui_frame_only(),
    )
elif config.MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_OPENAI_FRAME_ONLY:
    logger.warning(
        "MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_OPENAI_FRAME_ONLY is enabled: exposing "
        "production CSP origins with only OpenAI's nested-frame declaration"
    )
    _register_review_player_minimal_widget(
        uri=REVIEW_PLAYER_MINIMAL_CSP_OPENAI_FRAME_ONLY_WIDGET_URI,
        meta=_build_review_widget_meta_with_openai_frame_only(),
    )
elif config.MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_REDIRECT_ONLY:
    logger.warning(
        "MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_REDIRECT_ONLY is enabled: exposing "
        "production CSP origins with only the OpenAI redirect allowlist"
    )
    _register_review_player_minimal_widget(
        uri=REVIEW_PLAYER_MINIMAL_CSP_REDIRECT_ONLY_WIDGET_URI,
        meta=_build_review_widget_meta_with_redirect_only(),
    )
elif config.MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_NO_FRAME:
    logger.warning(
        "MCP_REVIEW_PLAYER_MINIMAL_UI_CSP_NO_FRAME is enabled: exposing "
        "production CSP origins without nested-frame metadata"
    )
    _register_review_player_minimal_widget(
        uri=REVIEW_PLAYER_MINIMAL_CSP_NO_FRAME_WIDGET_URI,
        meta=_build_review_widget_meta_without_frames(),
    )
elif config.MCP_REVIEW_PLAYER_MINIMAL_UI_CSP:
    logger.warning(
        "MCP_REVIEW_PLAYER_MINIMAL_UI_CSP is enabled: exposing open_player with "
        "a static UI placeholder and production widget metadata"
    )
    _register_review_player_minimal_widget(
        uri=REVIEW_PLAYER_MINIMAL_CSP_WIDGET_URI,
        meta=build_widget_meta(),
    )
elif config.MCP_REVIEW_PLAYER_MINIMAL_UI:
    logger.warning(
        "MCP_REVIEW_PLAYER_MINIMAL_UI is enabled: exposing open_player with a "
        "static player UI placeholder"
    )
    _register_review_player_minimal_widget(uri=REVIEW_PLAYER_MINIMAL_WIDGET_URI)
else:
    register_player_widget(mcp)
register_jobs_widget(mcp)


@mcp.custom_route("/.well-known/jwks.json", methods=["GET"])
async def jwks(_request: Request) -> JSONResponse:
    return JSONResponse(
        content={"keys": [public_jwk()]},
        headers={"Cache-Control": "public, max-age=300"},
    )


@mcp.custom_route(PLAYER_EMBED_PATH, methods=["GET"])
async def player_embed(_request: Request) -> Response:
    """Public nested player page for ChatGPT HLS (MSE needs ``media-src blob:``).

    Framed by the MCP Apps widget when the host sandbox blocks ``blob:`` on the
    parent document. No auth — the page accepts a public player site-key and a
    playback URL via the URL fragment (preferred) or ``postMessage`` from the
    parent widget. Fragment init matters because ChatGPT often drops
    parent→iframe messaging.
    """
    return Response(
        content=render_player_embed_html(),
        media_type="text/html; charset=utf-8",
        headers=player_embed_response_headers(),
    )


@mcp.custom_route("/.well-known/openai-apps-challenge", methods=["GET"])
async def openai_apps_challenge(_request: Request) -> Response:
    """Serve the OpenAI Apps domain-verification token as plain text.

    OpenAI fetches this endpoint immediately when "Verify Domain" is clicked
    during app submission and compares the body to the token it issued. The
    token must be served as ``text/plain`` (not JSON/HTML). When the token is
    not configured, return 404 so the path is unambiguously "not set up yet".
    """
    token = config.OPENAI_APPS_CHALLENGE_TOKEN
    if not token:
        return Response(status_code=404)
    return PlainTextResponse(token)


@mcp.custom_route("/.well-known/glama.json", methods=["GET"])
async def glama_connector_claim(_request: Request) -> Response:
    """Serve Glama connector ownership claim metadata.

    Glama fetches this from the connector host (e.g. mcp.qencode.com) and
    matches ``maintainers[].email`` to a Glama account. Empty list → 404.
    See https://glama.ai/mcp/schemas/connector.json
    """
    emails = config.GLAMA_MAINTAINER_EMAILS
    if not emails:
        return Response(status_code=404)
    return JSONResponse(
        content={
            "$schema": "https://glama.ai/mcp/schemas/connector.json",
            "maintainers": [{"email": email} for email in emails],
        },
        headers={"Cache-Control": "public, max-age=60"},
    )


def _configure_logging() -> None:
    """Make tool failures visible in the process log (QCD-5490).

    The usage hook logs expected failures at WARNING and crashes at ERROR with a
    redacted traceback. Without a handler on the root logger only the lastResort
    handler (WARNING+, bare message) would see them. Does nothing when the host
    process already configured logging.
    """
    root = logging.getLogger()
    if root.handlers:
        return
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def run() -> None:
    _configure_logging()
    try:
        mcp.run(
            transport="streamable-http",
            port=config.HTTP_PORT,
            **streamable_http_kwargs(),
        )
    except QencodeAPIError as e:
        raise SystemExit(str(e)) from e
