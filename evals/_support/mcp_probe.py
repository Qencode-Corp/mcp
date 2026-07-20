"""Sync HTTP probe: fake stack MCP responds and exposes tools."""

from __future__ import annotations

import time
from typing import Any
from urllib.parse import urlparse

import httpx

from tests._support.mcp_http import (
    DEFAULT_PROTOCOL_VERSION,
    MCP_PROTOCOL_VERSION_HEADER,
    MCP_SESSION_HEADER,
    _parse_sse_jsonrpc_payloads,
)

QENCODE_TOOLS = frozenset(
    {
        "get_job_status",
        "wait_for_job",
        "transcode_video",
        "start_encode2_raw",
        "search_qencode_docs",
    }
)


def _pick_result(response: httpx.Response) -> dict[str, Any]:
    content_type = response.headers.get("content-type", "")
    if "text/event-stream" in content_type:
        messages = _parse_sse_jsonrpc_payloads(response.text)
        if not messages:
            raise RuntimeError(f"SSE response empty: {response.text!r}")
        return messages[-1]
    return response.json()


def _origin_and_host(mcp_url: str) -> tuple[str, str]:
    parsed = urlparse(mcp_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    host = parsed.hostname or "127.0.0.1"
    return origin, host


def fetch_tool_names(mcp_url: str, bearer_token: str) -> list[str]:
    """Initialize session and return ``tools/list`` names."""
    origin, host = _origin_and_host(mcp_url)
    base_headers = {
        "Authorization": f"Bearer {bearer_token}",
        "Host": host,
        "Origin": origin,
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "X-API-Key": "eval-local",
    }
    session_id: str | None = None

    with httpx.Client(base_url=origin, timeout=10.0) as client:
        init_resp = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": DEFAULT_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "l4-probe", "version": "0.0.0"},
                },
            },
            headers=base_headers,
        )
        init_resp.raise_for_status()
        session_id = init_resp.headers.get(MCP_SESSION_HEADER)
        init_msg = _pick_result(init_resp)
        if "error" in init_msg:
            raise RuntimeError(f"initialize failed: {init_msg}")
        protocol_version = init_msg.get("result", {}).get(
            "protocolVersion", DEFAULT_PROTOCOL_VERSION
        )

        headers = dict(base_headers)
        if session_id:
            headers[MCP_SESSION_HEADER] = session_id
        headers[MCP_PROTOCOL_VERSION_HEADER] = protocol_version

        client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            headers=headers,
        )

        list_resp = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            headers=headers,
        )
        list_resp.raise_for_status()
        list_msg = _pick_result(list_resp)
        if "error" in list_msg:
            raise RuntimeError(f"tools/list failed: {list_msg}")
        tools = list_msg.get("result", {}).get("tools") or []
        return [str(t.get("name", "")) for t in tools if isinstance(t, dict)]


def wait_for_mcp_tools(
    mcp_url: str,
    bearer_token: str,
    *,
    timeout: float = 45.0,
    poll_interval: float = 0.5,
    require: frozenset[str] | None = QENCODE_TOOLS,
) -> list[str]:
    """Poll until MCP tools are reachable (stricter than ``/eval/health``)."""
    deadline = time.monotonic() + timeout
    last_error = ""
    while time.monotonic() < deadline:
        try:
            names = fetch_tool_names(mcp_url, bearer_token)
            if require is None or require.issubset(set(names)):
                return names
            last_error = f"tools/list missing {require - set(names)}; got {names}"
        except Exception as exc:
            last_error = str(exc)
        time.sleep(poll_interval)
    raise TimeoutError(f"MCP not ready at {mcp_url} within {timeout}s: {last_error}")
