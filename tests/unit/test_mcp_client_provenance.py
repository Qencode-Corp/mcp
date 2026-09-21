"""L2: MCP-client provenance (`_mcp_client` / `_mcp_client_id`) injection.

Every transcoding job submitted through the MCP layer must carry, alongside
the `query`, two provenance fields for stats/correlation:

* ``_mcp_client``    — normalized slug for the calling host. Prefer
  ``clientInfo.name``, then the 2026-07-28 ``_meta`` envelope, then the
  User-Agent product token (``"unknown"`` when none of those exist).
* ``_mcp_client_id`` — the OAuth ``client_id`` from the verified bearer token
  (``null`` when absent).

They sit at the wrapper level (siblings of ``query``) so they never collide
with user-defined query fields, are always present so the keys mark a job as
MCP-originated, and are server-authoritative so a caller cannot spoof them.
"""

from __future__ import annotations

import json

import pytest

import qencode_mcp.server.tools as tools_module
from qencode_mcp.client import QencodeClient
from qencode_mcp.server import start_encode2_raw, transcode_video
from qencode_mcp.server.tools import (
    _CLIENT_INFO_META_KEY,
    _mcp_client_identity,
    _normalize_mcp_client_slug,
)
from tests._support.tool_context import tool_auth_context
from tests.unit._fakes.factories import make_transcode_query

pytestmark = pytest.mark.unit


@pytest.fixture
def api_base_env() -> str:
    import os

    return os.environ["QENCODE_API_BASE"].rstrip("/")


# --- clientInfo fakes so we can exercise the session-derived slug ------------


class _FakeClientInfo:
    def __init__(self, name: object) -> None:
        self.name = name


class _FakeParams:
    def __init__(self, client_info: object) -> None:
        self.clientInfo = client_info


class _FakeSession:
    def __init__(self, client_params: object) -> None:
        self.client_params = client_params


class _FakeRequest:
    def __init__(self, headers: dict) -> None:
        self.headers = headers


class _FakeRequestContext:
    def __init__(self, *, request: object | None = None, meta: object | None = None) -> None:
        self.request = request
        self.meta = meta


class _FakeContext:
    def __init__(self, client_params: object, *, request_context: object | None = None) -> None:
        self.session = _FakeSession(client_params)
        self.request_context = request_context


def _patch_client_info(monkeypatch: pytest.MonkeyPatch, name: object) -> None:
    ctx = _FakeContext(_FakeParams(_FakeClientInfo(name)))
    monkeypatch.setattr(tools_module.mcp, "get_context", lambda: ctx)


def _patch_no_client_params(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _FakeContext(None)
    monkeypatch.setattr(tools_module.mcp, "get_context", lambda: ctx)


def _patch_request(
    monkeypatch: pytest.MonkeyPatch,
    *,
    client_name: object | None = None,
    user_agent: str | None = None,
    meta: dict | None = None,
) -> None:
    params = None if client_name is None else _FakeParams(_FakeClientInfo(client_name))
    request = _FakeRequest({"user-agent": user_agent}) if user_agent is not None else None
    ctx = _FakeContext(params, request_context=_FakeRequestContext(request=request, meta=meta))
    monkeypatch.setattr(tools_module.mcp, "get_context", lambda: ctx)


def _submitted_wrapper(fake) -> dict:
    """The full top-level object POSTed to /v1/start_encode2 (siblings of query)."""
    assert len(fake.calls) >= 2
    return json.loads(fake.calls[1].data["query"])


# --- slug normalization ------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("claude-ai", "claude-ai"),
        ("Claude-AI 1.2", "claude-ai-1.2"),
        ("cursor-vscode", "cursor-vscode"),
        ("ChatGPT", "chatgpt"),
        ("  Weird / Name!! ", "weird-name"),
        ("openai_mcp", "openai_mcp"),
        ("", "unknown"),
        ("   ", "unknown"),
        ("---", "unknown"),
        (None, "unknown"),
        (12345, "unknown"),
        ("x" * 200, "x" * 64),
    ],
)
def test_normalize_slug(raw, expected) -> None:
    assert _normalize_mcp_client_slug(raw) == expected


# --- client.start_encode2 wrapper injection ---------------------------------


@pytest.mark.asyncio
async def test_start_encode2_injects_provenance_wrapper(api_base_env, fake_qencode) -> None:
    import respx

    with respx.mock(assert_all_called=False) as router:
        fake_qencode.register_respx(router, api_base_env)
        client = QencodeClient()
        try:
            task = await client.create_task("sess")
            await client.start_encode2(
                "sess",
                task["task_token"],
                {"source": "https://example.com/a.mp4", "format": [{"output": "mp4"}]},
                mcp_client="claude-ai",
                mcp_client_id="oauth-123",
            )
        finally:
            await client.aclose()
    wrapper = json.loads(fake_qencode.calls[1].data["query"])
    assert wrapper["_mcp_client"] == "claude-ai"
    assert wrapper["_mcp_client_id"] == "oauth-123"
    # Provenance lives beside `query`, not inside it.
    assert "_mcp_client" not in wrapper["query"]


@pytest.mark.asyncio
async def test_start_encode2_defaults_and_no_caller_mutation(api_base_env, fake_qencode) -> None:
    import respx

    caller_query = {
        "query": {"source": "https://example.com/a.mp4", "format": [{"output": "mp4"}]}
    }
    with respx.mock(assert_all_called=False) as router:
        fake_qencode.register_respx(router, api_base_env)
        client = QencodeClient()
        try:
            task = await client.create_task("sess")
            await client.start_encode2("sess", task["task_token"], caller_query)
        finally:
            await client.aclose()
    wrapper = json.loads(fake_qencode.calls[1].data["query"])
    # Always present so the keys mark the job as MCP-originated.
    assert wrapper["_mcp_client"] == "unknown"
    assert wrapper["_mcp_client_id"] is None
    # The reserved fields must not leak back into the caller's dict.
    assert "_mcp_client" not in caller_query
    assert "_mcp_client_id" not in caller_query


@pytest.mark.asyncio
async def test_start_encode2_overwrites_spoofed_provenance(api_base_env, fake_qencode) -> None:
    import respx

    spoofed = {
        "_mcp_client": "totally-legit",
        "_mcp_client_id": "spoofed",
        "query": {"source": "https://example.com/a.mp4", "format": [{"output": "mp4"}]},
    }
    with respx.mock(assert_all_called=False) as router:
        fake_qencode.register_respx(router, api_base_env)
        client = QencodeClient()
        try:
            task = await client.create_task("sess")
            await client.start_encode2(
                "sess",
                task["task_token"],
                spoofed,
                mcp_client="cursor-vscode",
                mcp_client_id="oauth-real",
            )
        finally:
            await client.aclose()
    wrapper = json.loads(fake_qencode.calls[1].data["query"])
    assert wrapper["_mcp_client"] == "cursor-vscode"
    assert wrapper["_mcp_client_id"] == "oauth-real"


# --- end-to-end through the tools -------------------------------------------


@pytest.mark.asyncio
async def test_transcode_video_injects_provenance(respx_with_fake, monkeypatch) -> None:
    _, fake = respx_with_fake
    _patch_client_info(monkeypatch, "Claude Desktop")
    async with tool_auth_context(scopes=["transcoding:write"]):
        await transcode_video("https://example.com/in.mp4", [{"output": "mp4"}])
    wrapper = _submitted_wrapper(fake)
    assert wrapper["_mcp_client"] == "claude-desktop"
    # client_id comes from the verified bearer token (see tool_context fixture).
    assert wrapper["_mcp_client_id"] == "test-client"


@pytest.mark.asyncio
async def test_start_encode2_raw_injects_provenance(respx_with_fake, monkeypatch) -> None:
    _, fake = respx_with_fake
    _patch_client_info(monkeypatch, "cursor-vscode")
    async with tool_auth_context(scopes=["transcoding:write"]):
        await start_encode2_raw(make_transcode_query())
    wrapper = _submitted_wrapper(fake)
    assert wrapper["_mcp_client"] == "cursor-vscode"
    assert wrapper["_mcp_client_id"] == "test-client"


@pytest.mark.asyncio
async def test_provenance_defaults_to_unknown_without_client_info(
    respx_with_fake, monkeypatch
) -> None:
    _, fake = respx_with_fake
    _patch_no_client_params(monkeypatch)
    async with tool_auth_context(scopes=["transcoding:write"]):
        await transcode_video("https://example.com/in.mp4", [{"output": "mp4"}])
    wrapper = _submitted_wrapper(fake)
    assert wrapper["_mcp_client"] == "unknown"
    assert wrapper["_mcp_client_id"] == "test-client"


# --- identity helper unit-level ---------------------------------------------


@pytest.mark.asyncio
async def test_identity_handles_missing_request_context(monkeypatch) -> None:
    """No live MCP request → get_context().session raises → slug is 'unknown'."""

    def _boom() -> None:
        raise LookupError("no request context")

    monkeypatch.setattr(tools_module.mcp, "get_context", _boom)
    async with tool_auth_context(scopes=["transcoding:write"]):
        slug, client_id = _mcp_client_identity()
    assert slug == "unknown"
    assert client_id == "test-client"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("user_agent", "expected"),
    [
        ("openai-mcp/1.0.0", "openai-mcp"),
        ("Claude-User", "claude-user"),
        ("Cursor/3.14.7 (win32 x64)", "cursor"),
        ("claude-code/2.1.0 (cli)", "claude-code"),
    ],
)
async def test_identity_falls_back_to_user_agent_product(
    monkeypatch, user_agent: str, expected: str
) -> None:
    """Stateless HTTP has no session clientInfo — UA is the surviving signal."""
    _patch_request(monkeypatch, user_agent=user_agent)
    async with tool_auth_context(scopes=["transcoding:write"]):
        slug, client_id = _mcp_client_identity()
    assert slug == expected
    assert client_id == "test-client"


@pytest.mark.asyncio
async def test_identity_reads_client_info_from_request_meta(monkeypatch) -> None:
    """Modern envelope can carry clientInfo without populating client_params."""
    _patch_request(
        monkeypatch,
        meta={_CLIENT_INFO_META_KEY: {"name": "openai-chatgpt", "version": "1"}},
    )
    async with tool_auth_context(scopes=["transcoding:write"]):
        slug, _client_id = _mcp_client_identity()
    assert slug == "openai-chatgpt"


@pytest.mark.asyncio
async def test_identity_prefers_client_info_over_user_agent(monkeypatch) -> None:
    _patch_request(
        monkeypatch,
        client_name="Claude Desktop",
        user_agent="openai-mcp/1.0.0",
    )
    async with tool_auth_context(scopes=["transcoding:write"]):
        slug, _client_id = _mcp_client_identity()
    assert slug == "claude-desktop"


@pytest.mark.asyncio
async def test_transcode_video_uses_user_agent_when_session_is_empty(
    respx_with_fake, monkeypatch
) -> None:
    _, fake = respx_with_fake
    _patch_request(monkeypatch, user_agent="openai-mcp/1.0.0")
    async with tool_auth_context(scopes=["transcoding:write"]):
        await transcode_video("https://example.com/in.mp4", [{"output": "mp4"}])
    wrapper = _submitted_wrapper(fake)
    assert wrapper["_mcp_client"] == "openai-mcp"
    assert wrapper["_mcp_client_id"] == "test-client"
