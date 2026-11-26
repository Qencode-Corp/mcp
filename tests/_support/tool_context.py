"""Run MCP tool handlers in tests with a fake logged-in user."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser

from qencode_mcp import bridge
from qencode_mcp.auth import AccessTokenWithClaims


def _make_access_token(
    *,
    scopes: list[str] | None = None,
    sub: str = "test-user",
    project_id: str = "test-project",
    reauth_required: bool = False,
) -> AccessTokenWithClaims:
    scope_list = scopes or ["transcoding:read", "transcoding:write"]
    return AccessTokenWithClaims(
        token="test-bearer",
        client_id="test-client",
        scopes=scope_list,
        expires_at=None,
        resource=None,
        sub=sub,
        qencode_project_id=project_id,
        qencode_account_id="test-account",
        reauth_required=reauth_required,
    )


@asynccontextmanager
async def tool_auth_context(
    *,
    scopes: list[str] | None = None,
    sub: str = "test-user",
    reauth_required: bool = False,
) -> AsyncIterator[AccessTokenWithClaims]:
    """Set auth context and clear portal session cache for one tool invocation."""
    user = AuthenticatedUser(
        _make_access_token(scopes=scopes, sub=sub, reauth_required=reauth_required)
    )
    token = auth_context_var.set(user)
    bridge._session_cache.clear()
    try:
        yield user.access_token
    finally:
        auth_context_var.reset(token)
        bridge._session_cache.clear()


def reset_tool_client() -> None:
    """Force the next tool call to build a fresh ``QencodeClient``."""
    import qencode_mcp.server.tools as tools_module

    tools_module._client = None
