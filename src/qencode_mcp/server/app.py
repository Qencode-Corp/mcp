"""FastMCP application setup: auth, transport security, resource registration, run()."""

from __future__ import annotations

import json
import urllib.parse

from mcp.server.auth.middleware.bearer_auth import RequireAuthMiddleware
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.resources import FunctionResource
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl, AnyUrl
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.routing import Route
from starlette.types import Send

from .. import docs as docs_module
from ..auth import QencodeTokenVerifier
from ..bridge import public_jwk
from ..config import config
from ..dos import install_dos_limits
from ..errors import QencodeAPIError
from .instructions import SERVER_INSTRUCTIONS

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
            "127.0.0.1",
            "localhost",
        )
        if host
    )
)
_transport_security = TransportSecuritySettings(
    allowed_hosts=_allowed_hosts,
    allowed_origins=[config.RESOURCE_URL.rstrip("/")],
)


mcp = FastMCP(
    "qencode",
    instructions=SERVER_INSTRUCTIONS,
    auth=_auth_settings,
    token_verifier=QencodeTokenVerifier(),
    host=config.HTTP_HOST,
    port=config.HTTP_PORT,
    transport_security=_transport_security,
)


def _install_oauth_client_hints(mcp_instance: FastMCP) -> None:
    """Publish full authorize scopes for MCP OAuth discovery.

    FastMCP maps ``AuthSettings.required_scopes`` to both PRM ``scopes_supported``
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
    mcp_path = mcp_instance.settings.streamable_http_path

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

    def streamable_http_app_with_oauth_hints():
        app = original()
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

# L5/MCP10: wrap every ASGI app FastMCP produces with a request-size cap.
# Patched on the instance because FastMCP exposes no middleware hook and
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
                uri=AnyUrl(entry.uri),
                name=entry.title,
                description=entry.summary,
                mime_type=mime,
                fn=(lambda e=entry: e.read()),
            )
        )


_register_resources()


@mcp.custom_route("/.well-known/jwks.json", methods=["GET"])
async def jwks(_request: Request) -> JSONResponse:
    return JSONResponse(
        content={"keys": [public_jwk()]},
        headers={"Cache-Control": "public, max-age=300"},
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


def run() -> None:
    try:
        mcp.run(transport="streamable-http")
    except QencodeAPIError as e:
        raise SystemExit(str(e)) from e
