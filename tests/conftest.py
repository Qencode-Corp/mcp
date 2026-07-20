"""Pytest fixtures for offline MCP protocol and unit tests."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator

import pytest
import respx
from asgi_lifespan import LifespanManager

from tests._support import network_guard  # noqa: F401 — session autouse NO_NETWORK guard
from tests._support.auth import mint_access_token
from tests._support.env import install_test_env
from tests._support.mcp_http import McpStreamableClient
from tests._support.mocks import register_upstream_mocks

# Must run before ``import qencode_mcp.server`` (config reads env at import time).
install_test_env()


@pytest.fixture
def protocol_version() -> str:
    return os.environ.get("MCP_TEST_PROTOCOL_VERSION", "2025-11-25")


@pytest.fixture
def test_config() -> dict[str, str]:
    return {
        "resource_url": os.environ["MCP_RESOURCE_URL"],
        "as_issuer": os.environ["AS_ISSUER"],
        "as_jwks_url": os.environ["AS_JWKS_URL"],
        "portal_derive_url": os.environ["PORTAL_DERIVE_URL"],
        "qencode_api_base": os.environ["QENCODE_API_BASE"],
    }


@pytest.fixture
def bearer_token(test_config: dict[str, str]) -> str:
    return mint_access_token(
        resource_url=test_config["resource_url"],
        as_issuer=test_config["as_issuer"],
    )


@pytest.fixture
def respx_router(test_config: dict[str, str]) -> respx.MockRouter:
    with respx.mock(assert_all_called=False) as router:
        register_upstream_mocks(
            router,
            as_jwks_url=test_config["as_jwks_url"],
            portal_derive_url=test_config["portal_derive_url"],
            qencode_api_base=test_config["qencode_api_base"],
        )
        yield router


@pytest.fixture
async def mcp_asgi_app(respx_router: respx.MockRouter) -> AsyncIterator:  # noqa: ARG001
    """Starlette app with streamable-HTTP session manager lifespan started."""
    from qencode_mcp.server.app import mcp

    # FastMCP caches StreamableHTTPSessionManager; each run() is one-shot per instance.
    mcp._session_manager = None
    app = mcp.streamable_http_app()
    try:
        async with LifespanManager(app):
            yield app
    finally:
        mcp._session_manager = None


@pytest.fixture
async def mcp_client(
    mcp_asgi_app,
    bearer_token: str,
    test_config: dict[str, str],
    protocol_version: str,
) -> AsyncIterator[McpStreamableClient]:
    client = McpStreamableClient(
        mcp_asgi_app,
        base_url=test_config["resource_url"],
        bearer_token=bearer_token,
        protocol_version=protocol_version,
    )
    try:
        yield client
    finally:
        await client.close()
