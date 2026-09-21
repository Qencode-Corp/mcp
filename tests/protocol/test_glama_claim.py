"""Glama connector ownership claim at ``/.well-known/glama.json``."""

from __future__ import annotations

import pytest

from tests._support.mcp_http import make_asgi_http_client


@pytest.mark.asyncio
async def test_glama_json_404_when_empty(mcp_asgi_app, test_config, monkeypatch) -> None:
    from qencode_mcp import config as config_mod

    monkeypatch.setattr(config_mod.config, "GLAMA_MAINTAINER_EMAILS", [])
    async with make_asgi_http_client(mcp_asgi_app, test_config["resource_url"]) as http:
        resp = await http.get("/.well-known/glama.json")
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_glama_json_has_no_baked_in_maintainer(mcp_asgi_app, test_config) -> None:
    """The claim address comes from the environment only — never from the source."""
    from qencode_mcp import config as config_mod

    assert config_mod.config.GLAMA_MAINTAINER_EMAILS == []
    async with make_asgi_http_client(mcp_asgi_app, test_config["resource_url"]) as http:
        resp = await http.get("/.well-known/glama.json")
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_glama_json_returns_maintainers(mcp_asgi_app, test_config, monkeypatch) -> None:
    from qencode_mcp import config as config_mod

    monkeypatch.setattr(
        config_mod.config,
        "GLAMA_MAINTAINER_EMAILS",
        ["owner@example.com", "mcp@example.com"],
    )
    async with make_asgi_http_client(mcp_asgi_app, test_config["resource_url"]) as http:
        resp = await http.get("/.well-known/glama.json")
    assert resp.status_code == 200
    body = resp.json()
    assert body["$schema"] == "https://glama.ai/mcp/schemas/connector.json"
    assert body["maintainers"] == [
        {"email": "owner@example.com"},
        {"email": "mcp@example.com"},
    ]
