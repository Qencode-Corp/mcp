"""Minimal streamable-HTTP MCP client for protocol tests (raw JSON-RPC on the wire)."""

from __future__ import annotations

import json
import re
from typing import Any

import httpx
from httpx import ASGITransport

MCP_SESSION_HEADER = "mcp-session-id"
MCP_PROTOCOL_VERSION_HEADER = "mcp-protocol-version"
DEFAULT_PROTOCOL_VERSION = "2025-11-25"


def _parse_sse_jsonrpc_payloads(body: str) -> list[dict[str, Any]]:
    """Extract JSON-RPC objects from SSE ``data:`` lines."""
    payloads: list[dict[str, Any]] = []
    for line in body.splitlines():
        if not line.startswith("data:"):
            continue
        raw = line[len("data:") :].strip()
        if not raw:
            continue
        payloads.append(json.loads(raw))
    return payloads


def _pick_jsonrpc_result(response: httpx.Response) -> dict[str, Any]:
    content_type = response.headers.get("content-type", "")
    if "text/event-stream" in content_type:
        messages = _parse_sse_jsonrpc_payloads(response.text)
        if not messages:
            raise AssertionError(f"SSE response had no data lines: {response.text!r}")
        # Last message is usually the JSON-RPC response for the request.
        return messages[-1]
    return response.json()


class McpStreamableClient:
    """POST JSON-RPC to ``/mcp`` with OAuth Bearer and transport security headers."""

    def __init__(
        self,
        app: Any,
        *,
        base_url: str,
        bearer_token: str,
        protocol_version: str = DEFAULT_PROTOCOL_VERSION,
    ) -> None:
        self._protocol_version = protocol_version
        self._session_id: str | None = None
        origin = base_url.rstrip("/")
        host = re.sub(r"^https?://", "", origin).split("/")[0]
        self._http = httpx.AsyncClient(
            transport=ASGITransport(app=app),
            base_url=origin,
            headers={
                "Authorization": f"Bearer {bearer_token}",
                "Host": host.split(":")[0] if host else "127.0.0.1",
                "Origin": origin,
                "Accept": "application/json, text/event-stream",
            },
        )

    @property
    def session_id(self) -> str | None:
        return self._session_id

    @property
    def negotiated_protocol_version(self) -> str:
        return self._protocol_version

    def set_bearer_token(self, token: str | None) -> None:
        """Replace or remove the Authorization header (per-request re-validation tests)."""
        if token:
            self._http.headers["Authorization"] = f"Bearer {token}"
        else:
            self._http.headers.pop("Authorization", None)

    def set_user_agent(self, user_agent: str | None) -> None:
        """Set the ``User-Agent`` the server sees on every subsequent request.

        Under stateless HTTP this is the ONLY per-request host signal — the
        server keeps no session, so ``clientInfo`` from ``initialize`` is not
        available to later ``tools/call`` requests. Host-gated behavior
        (``open_player``'s CSP policy and nested-embed decision) therefore has
        to be driven from here, using the real strings hosts send:
        ``openai-mcp/1.0.0``, ``Claude-User``, ``Cursor/<version> (<platform>)``.
        """
        if user_agent:
            self._http.headers["User-Agent"] = user_agent
        else:
            self._http.headers.pop("User-Agent", None)

    async def close(self) -> None:
        await self._http.aclose()

    def _session_headers(self, *, include_protocol_version: bool) -> dict[str, str]:
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if self._session_id:
            headers[MCP_SESSION_HEADER] = self._session_id
        if include_protocol_version:
            headers[MCP_PROTOCOL_VERSION_HEADER] = self._protocol_version
        return headers

    async def post_raw(
        self,
        body: bytes,
        *,
        content_type: str = "application/json",
        include_protocol_version: bool = True,
    ) -> httpx.Response:
        """Send an exact HTTP body (for parse-error and wire-format tests)."""
        headers = self._session_headers(include_protocol_version=include_protocol_version)
        headers["Content-Type"] = content_type
        response = await self._http.post("/mcp", content=body, headers=headers)
        if sid := response.headers.get(MCP_SESSION_HEADER):
            self._session_id = sid
        return response

    async def post_json(
        self,
        message: dict[str, Any],
        *,
        include_protocol_version: bool = True,
    ) -> httpx.Response:
        """Send a pre-built JSON-RPC object (full control over ``id`` and fields)."""
        method = message.get("method", "")
        include_proto = include_protocol_version and method != "initialize"
        headers = self._session_headers(include_protocol_version=include_proto)
        response = await self._http.post("/mcp", json=message, headers=headers)
        if sid := response.headers.get(MCP_SESSION_HEADER):
            self._session_id = sid
        return response

    async def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        request_id: int | str = 1,
        notification: bool = False,
    ) -> httpx.Response:
        body: dict[str, Any] = {
            "jsonrpc": "2.0",
            "method": method,
        }
        if params is not None:
            body["params"] = params
        if not notification:
            body["id"] = request_id

        response = await self.post_json(
            body,
            include_protocol_version=method != "initialize",
        )
        if sid := response.headers.get(MCP_SESSION_HEADER):
            self._session_id = sid
        return response

    async def initialize(
        self,
        *,
        protocol_version: str | None = None,
        client_info: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        version = protocol_version or self._protocol_version
        response = await self.request(
            "initialize",
            {
                "protocolVersion": version,
                "capabilities": {},
                "clientInfo": client_info or {"name": "qencode-mcp-test", "version": "0.0.0"},
            },
            request_id=1,
        )
        assert response.status_code == 200, response.text
        message = _pick_jsonrpc_result(response)
        assert "error" not in message, message
        result = message["result"]
        self._protocol_version = result.get("protocolVersion", version)
        return result

    async def notify_initialized(self) -> httpx.Response:
        return await self.request("notifications/initialized", notification=True)

    async def get(
        self,
        path: str = "/mcp",
        *,
        accept: str | None = None,
        include_protocol_version: bool = True,
    ) -> httpx.Response:
        headers = self._session_headers(include_protocol_version=include_protocol_version)
        if accept is not None:
            headers["Accept"] = accept
        return await self._http.get(path, headers=headers)

    async def delete(
        self,
        path: str = "/mcp",
        *,
        include_protocol_version: bool = True,
    ) -> httpx.Response:
        headers = self._session_headers(include_protocol_version=include_protocol_version)
        return await self._http.delete(path, headers=headers)

    async def fetch_protected_resource_metadata(self) -> httpx.Response:
        """GET ``/.well-known/oauth-protected-resource`` (no MCP session)."""
        return await self._http.get("/.well-known/oauth-protected-resource")


def origin_and_host(base_url: str) -> tuple[str, str]:
    origin = base_url.rstrip("/")
    host = re.sub(r"^https?://", "", origin).split("/")[0]
    return origin, host.split(":")[0] if host else "127.0.0.1"


def mcp_post_headers(
    base_url: str,
    *,
    bearer_token: str | None = None,
    session_id: str | None = None,
    protocol_version: str | None = None,
) -> dict[str, str]:
    origin, host = origin_and_host(base_url)
    headers = {
        "Host": host,
        "Origin": origin,
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    if bearer_token:
        headers["Authorization"] = f"Bearer {bearer_token}"
    if session_id:
        headers[MCP_SESSION_HEADER] = session_id
    if protocol_version:
        headers[MCP_PROTOCOL_VERSION_HEADER] = protocol_version
    return headers


def make_asgi_http_client(app: Any, base_url: str) -> httpx.AsyncClient:
    origin, _ = origin_and_host(base_url)
    return httpx.AsyncClient(transport=ASGITransport(app=app), base_url=origin)


async def post_mcp_raw(
    http: httpx.AsyncClient,
    message: dict[str, Any],
    *,
    headers: dict[str, str],
) -> httpx.Response:
    return await http.post("/mcp", json=message, headers=headers)
