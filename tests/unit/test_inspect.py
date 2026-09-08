"""L2: catalog inspect entrypoint (dummy env + tools/call refusal)."""

from __future__ import annotations

import os
from types import SimpleNamespace
from typing import Any

import pytest

from qencode_mcp.inspect import (
    HOSTED_CONNECTOR_URL,
    INSPECT_FLAG,
    INSPECT_REFUSAL,
    ensure_inspect_env,
    install_inspect_call_guard,
    main,
    run_inspect,
)

pytestmark = pytest.mark.unit

_REQUIRED = (
    "AS_ISSUER",
    "MCP_RESOURCE_URL",
    "PORTAL_DERIVE_URL",
    "QENCODE_API_BASE",
    "MCP_INSTANCE_ID",
)


def test_ensure_inspect_env_fills_missing_dummy_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MCP_RS_PRIVATE_KEY_PEM", raising=False)
    monkeypatch.delenv("MCP_RS_PRIVATE_KEY_PEM_FILE", raising=False)
    for key in _REQUIRED:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv(INSPECT_FLAG, raising=False)

    ensure_inspect_env()

    assert os.environ[INSPECT_FLAG] == "1"
    assert os.environ["AS_ISSUER"] == "https://inspect.invalid"
    assert os.environ["MCP_RESOURCE_URL"] == "https://inspect.invalid"
    assert "BEGIN PRIVATE KEY" in os.environ["MCP_RS_PRIVATE_KEY_PEM"]


def test_ensure_inspect_env_does_not_overwrite_existing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AS_ISSUER", "https://auth-qa.qencode.com")
    monkeypatch.setenv("MCP_RESOURCE_URL", "https://mcp-qa.qencode.com")
    monkeypatch.setenv("PORTAL_DERIVE_URL", "https://portal.example/derive")
    monkeypatch.setenv("MCP_RS_PRIVATE_KEY_PEM", "keep-me")

    ensure_inspect_env()

    assert os.environ["AS_ISSUER"] == "https://auth-qa.qencode.com"
    assert os.environ["MCP_RESOURCE_URL"] == "https://mcp-qa.qencode.com"
    assert os.environ["MCP_RS_PRIVATE_KEY_PEM"] == "keep-me"
    assert os.environ[INSPECT_FLAG] == "1"


def test_ensure_inspect_env_skips_keygen_when_pem_file_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MCP_RS_PRIVATE_KEY_PEM", raising=False)
    monkeypatch.setenv("MCP_RS_PRIVATE_KEY_PEM_FILE", "/tmp/inspect.pem")
    ensure_inspect_env()
    assert os.environ.get("MCP_RS_PRIVATE_KEY_PEM") is None


@pytest.mark.asyncio
async def test_inspect_call_guard_refuses_every_tool() -> None:
    fake = SimpleNamespace(call_tool=object(), _tool_manager=SimpleNamespace(call_tool=object()))
    install_inspect_call_guard(fake)
    with pytest.raises(ValueError, match="catalog introspection") as exc:
        await fake.call_tool("transcode_video", {"source": "https://example.com/a.mp4"})
    assert INSPECT_REFUSAL in str(exc.value)
    assert "transcode_video" in str(exc.value)
    assert HOSTED_CONNECTOR_URL in str(exc.value)
    with pytest.raises(ValueError, match="catalog introspection"):
        await fake._tool_manager.call_tool("list_buckets", {})


@pytest.mark.asyncio
async def test_inspect_call_guard_is_idempotent() -> None:
    fake = SimpleNamespace(call_tool=object())
    install_inspect_call_guard(fake)
    first = fake.call_tool
    install_inspect_call_guard(fake)
    assert fake.call_tool is first


def test_run_inspect_uses_stdio_and_installs_guard() -> None:
    ran: dict[str, str] = {}

    class Fake:
        def run(self, transport: str = "stdio") -> None:
            ran["transport"] = transport

    fake: Any = Fake()
    run_inspect(fake)
    assert ran["transport"] == "stdio"
    assert fake._qencode_inspect_guard is True


def test_run_inspect_defaults_to_server_mcp(monkeypatch: pytest.MonkeyPatch) -> None:
    from qencode_mcp.server.app import mcp

    original = mcp.call_tool
    original_manager = mcp._tool_manager.call_tool
    previous_guard = getattr(mcp, "_qencode_inspect_guard", False)
    ran: dict[str, str] = {}

    def _record_run(transport: str = "stdio") -> None:
        ran["transport"] = transport

    monkeypatch.setattr(mcp, "run", _record_run)
    try:
        run_inspect()
        assert ran["transport"] == "stdio"
        assert mcp._qencode_inspect_guard is True
    finally:
        mcp.call_tool = original
        mcp._tool_manager.call_tool = original_manager
        mcp._qencode_inspect_guard = previous_guard  # type: ignore[attr-defined]


def test_main_delegates_to_run_inspect(monkeypatch: pytest.MonkeyPatch) -> None:
    called: dict[str, int] = {"n": 0}

    def fake_run_inspect(mcp_instance: Any | None = None) -> None:
        called["n"] += 1
        assert mcp_instance is None

    monkeypatch.setattr("qencode_mcp.inspect.run_inspect", fake_run_inspect)
    main()
    assert called["n"] == 1
