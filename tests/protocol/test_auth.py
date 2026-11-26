"""L1: OAuth on streamable HTTP."""

from __future__ import annotations

import pytest

from qencode_mcp.config import config
from qencode_mcp.server.app import OAUTH_SCOPES_SUPPORTED
from qencode_mcp.usage.emitter import UsageEmitter
from qencode_mcp.usage.instrument import set_emitter
from tests._support.auth import mint_access_token
from tests._support.jsonrpc import single_jsonrpc_message
from tests._support.mcp_http import (
    make_asgi_http_client,
    mcp_post_headers,
    post_mcp_raw,
)
from tests._support.protocol import handshake
from tests.unit._fakes.usage_sink import FakeUsageSink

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


def _track(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "USAGE_TRACKING_ENABLED", True)
    monkeypatch.setattr(config, "CLICKHOUSE_DSN", "http://clickhouse.test")


async def _refused_row(
    mcp_asgi_app,
    test_config: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    token: str | None,
) -> tuple[object, dict]:
    _track(monkeypatch)
    sink = FakeUsageSink()
    emitter = UsageEmitter(sink, batch_size=1, flush_interval=0.05)
    set_emitter(emitter)
    headers = mcp_post_headers(test_config["resource_url"], bearer_token=token)
    headers["User-Agent"] = "Claude-User"
    try:
        async with make_asgi_http_client(mcp_asgi_app, test_config["resource_url"]) as http:
            response = await post_mcp_raw(http, _INIT, headers=headers)
        await emitter.aclose()
    finally:
        set_emitter(None)
    assert len(sink.rows) == 1, sink.rows
    return response, sink.rows[0]


@pytest.mark.asyncio
async def test_missing_and_expired_bearers_are_their_own_rows(
    mcp_asgi_app,
    test_config: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    response, row = await _refused_row(mcp_asgi_app, test_config, monkeypatch, None)
    assert response.status_code == 401
    assert row["tool_name"] == ""
    assert row["outcome"] == "refused"
    assert row["error_category"] == "auth"
    assert row["error_detail"] == "missing_token"
    assert row["user_sub"] == ""
    assert row["user_agent_raw"] == "Claude-User"

    expired = mint_access_token(
        resource_url=test_config["resource_url"],
        as_issuer=test_config["as_issuer"],
        sub="user_abc",
        expired=True,
    )
    response, row = await _refused_row(mcp_asgi_app, test_config, monkeypatch, expired)
    assert response.status_code == 401
    assert row["error_detail"] == "expired"
    assert row["user_sub"] == "abc"
    assert row["project_id"] == "test-project"
    assert row["client_name"] == ""
    assert '"client_id":"test-mcp-client"' in row["args_json"]
    assert expired not in str(row)


@pytest.mark.asyncio
async def test_insufficient_scope_is_a_refusal_row(
    mcp_asgi_app,
    test_config: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = mint_access_token(
        resource_url=test_config["resource_url"],
        as_issuer=test_config["as_issuer"],
        sub="user_abc",
        scopes=["transcoding:read"],
    )
    response, row = await _refused_row(mcp_asgi_app, test_config, monkeypatch, token)
    assert response.status_code == 403
    assert row["error_detail"] == "insufficient_scope"
    assert row["scope_required"] == "transcoding:write"
    assert row["user_sub"] == "abc"
    assert row["client_name"] == ""
    assert '"client_id":"test-mcp-client"' in row["args_json"]
    assert token not in str(row)


@pytest.mark.asyncio
async def test_idle_grant_refuses_the_tool_and_keeps_the_list(
    mcp_client,
    test_config: dict[str, str],
) -> None:
    mcp_client.set_bearer_token(
        mint_access_token(
            resource_url=test_config["resource_url"],
            as_issuer=test_config["as_issuer"],
            reauth_required=True,
        )
    )
    await handshake(mcp_client)
    listed = single_jsonrpc_message(await mcp_client.request("tools/list", request_id=2))
    assert "error" not in listed, listed
    assert listed["result"]["tools"]

    called = await mcp_client.request(
        "tools/call",
        {"name": "search_qencode_docs", "arguments": {"query": "hls"}},
        request_id=3,
    )
    message = single_jsonrpc_message(called)
    assert "error" not in message, message
    result = message["result"]
    assert result.get("isError") is not True, result
    texts = [b.get("text", "") for b in result["content"] if b.get("type") == "text"]
    assert "idle for 30 days" in "\n".join(texts)
