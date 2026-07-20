"""L1: OAuth on streamable HTTP."""

from __future__ import annotations

import pytest

from qencode_mcp.server.app import OAUTH_SCOPES_SUPPORTED
from tests._support.auth import mint_access_token
from tests._support.mcp_http import (
    make_asgi_http_client,
    mcp_post_headers,
    post_mcp_raw,
)
from tests._support.protocol import handshake

pytestmark = [pytest.mark.protocol, pytest.mark.asyncio]

_INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "t", "version": "0"},
    },
}


@pytest.mark.asyncio
@pytest.mark.parametrize("token_kind", ["none", "bad-jwt", "wrong-aud", "expired"])
async def test_initialize_rejects_invalid_bearer(
    mcp_asgi_app,
    test_config: dict[str, str],
    token_kind: str,
) -> None:
    base = test_config["resource_url"]
    if token_kind == "none":
        token = None
    elif token_kind == "wrong-aud":
        token = mint_access_token(
            resource_url="https://wrong.example",
            as_issuer=test_config["as_issuer"],
        )
    elif token_kind == "expired":
        token = mint_access_token(
            resource_url=base,
            as_issuer=test_config["as_issuer"],
            expired=True,
        )
    else:
        token = "not-a-jwt"

    async with make_asgi_http_client(mcp_asgi_app, base) as http:
        response = await post_mcp_raw(
            http,
            _INIT,
            headers=mcp_post_headers(base, bearer_token=token),
        )
    assert response.status_code == 401
    www_auth = response.headers.get("www-authenticate", "")
    if token_kind == "none":
        assert "resource_metadata=" in www_auth
        assert f'scope="{" ".join(OAUTH_SCOPES_SUPPORTED)}"' in www_auth
    else:
        assert 'error="invalid_token"' in www_auth, www_auth


@pytest.mark.asyncio
async def test_protected_resource_and_token_revalidation(
    mcp_client,
    test_config: dict[str, str],
) -> None:
    body = (await mcp_client.fetch_protected_resource_metadata()).json()
    assert test_config["as_issuer"].rstrip("/") in [
        s.rstrip("/") for s in body["authorization_servers"]
    ]
    assert body["scopes_supported"] == OAUTH_SCOPES_SUPPORTED
    # PRM must advertise the canonical ``…/mcp`` endpoint (RFC 9728 strict clients like
    # Gemini CLI compare it against the URL they connected to), not the bare host.
    assert body["resource"].rstrip("/") == test_config["resource_url"].rstrip("/") + "/mcp"

    await handshake(mcp_client)
    mcp_client.set_bearer_token(
        mint_access_token(
            resource_url="https://wrong.example",
            as_issuer=test_config["as_issuer"],
        ),
    )
    assert (await mcp_client.request("ping", request_id=2)).status_code == 401


@pytest.mark.asyncio
async def test_read_only_token_rejected_at_transport(
    mcp_asgi_app,
    test_config: dict[str, str],
) -> None:
    """Transport requires both transcoding scopes; OIDC scopes are authorize-only."""
    token = mint_access_token(
        resource_url=test_config["resource_url"],
        as_issuer=test_config["as_issuer"],
        scopes=["transcoding:read"],
    )
    async with make_asgi_http_client(mcp_asgi_app, test_config["resource_url"]) as http:
        response = await post_mcp_raw(
            http,
            _INIT,
            headers=mcp_post_headers(test_config["resource_url"], bearer_token=token),
        )
    assert response.status_code == 403
    www_auth = response.headers.get("www-authenticate", "")
    assert 'error="insufficient_scope"' in www_auth, www_auth
    assert f'scope="{" ".join(OAUTH_SCOPES_SUPPORTED)}"' in www_auth
