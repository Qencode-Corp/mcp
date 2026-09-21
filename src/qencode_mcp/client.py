"""HTTP client for the Qencode Transcoding API.

Each call takes a session token derived per-user via the portal bridge.
The client itself is stateless — no API key, no token cache.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx

from .config import config
from .errors import QencodeAPIError

DEFAULT_TIMEOUT = 30.0
# Public ``/v1/status`` used to reject more than two tokens (error 21).
# The backend cap is being raised to 20 to match ``list_jobs``; we POST at
# most this many per call and split to pairs if 21 still comes back.
STATUS_TOKEN_BATCH = 20


class QencodeClient:
    def __init__(self, timeout: float = DEFAULT_TIMEOUT):
        self.base_url = config.QENCODE_API_BASE.rstrip("/")
        self._http = httpx.AsyncClient(timeout=timeout)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> QencodeClient:
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.aclose()

    async def _post(self, path: str, data: dict[str, Any]) -> dict[str, Any]:
        return await self._post_url(f"{self.base_url}{path}", data)

    async def _post_url(self, url: str, data: dict[str, Any]) -> dict[str, Any]:
        for attempt in range(2):
            try:
                resp = await self._http.post(url, data=data)
                break
            except (httpx.RemoteProtocolError, httpx.ReadError, httpx.ConnectError):
                if attempt == 1:
                    raise
                await asyncio.sleep(0.5)
        resp.raise_for_status()
        body = resp.json()
        code = body.get("error", 0)
        if code != 0:
            raise QencodeAPIError(
                code=code,
                message=body.get("message") or body.get("error_description"),
                response=body,
            )
        return body

    async def create_task(self, session_token: str) -> dict[str, Any]:
        return await self._post("/v1/create_task", {"token": session_token})

    async def start_encode2(
        self,
        session_token: str,
        task_token: str,
        query: dict[str, Any],
        payload: str | None = None,
        mcp_client: str | None = None,
        mcp_client_id: str | None = None,
    ) -> dict[str, Any]:
        if "query" in query and isinstance(query["query"], dict):
            # Copy so the reserved fields below never leak back into the
            # caller's dict (start_encode2_raw passes the user's object).
            wrapped = dict(query)
        else:
            wrapped = {"query": query}
        # MCP provenance (for stats/correlation): sit alongside `query`, never
        # inside it — so they can't collide with user-defined query fields.
        # Always overwrite so a caller-supplied `_mcp_client*` can't spoof the
        # value, and always present so the mere presence of these keys marks a
        # job as MCP-originated (`_mcp_client` defaults to "unknown").
        wrapped["_mcp_client"] = mcp_client or "unknown"
        wrapped["_mcp_client_id"] = mcp_client_id
        data: dict[str, Any] = {
            "task_token": task_token,
            "query": json.dumps(wrapped),
        }
        if payload is not None:
            data["payload"] = payload
        return await self._post("/v1/start_encode2", data)

    async def status(self, session_token: str, task_token: str) -> dict[str, Any]:
        body = await self._post("/v1/status", {"task_tokens": task_token})
        statuses = body.get("statuses") or {}
        return statuses.get(task_token, body)

    async def status_many(
        self, session_token: str, task_tokens: list[str]
    ) -> dict[str, Any]:
        """Return ``{token: status}`` from batched ``/v1/status`` calls.

        ``task_tokens`` is sent as a comma-separated form field — the same
        shape ``status`` already used for a single token. ``session_token`` is
        accepted for call-site symmetry with the other methods; the public
        status endpoint authorises on the task token itself.

        Tokens are posted in chunks of ``STATUS_TOKEN_BATCH``. If a chunk
        still returns error 21 (legacy two-token cap), it is retried as
        pairs so a 20-job card works before and after the backend raise.
        """
        if not task_tokens:
            return {}
        return await self._status_chunks(task_tokens, STATUS_TOKEN_BATCH)

    async def _status_chunks(
        self, task_tokens: list[str], batch: int
    ) -> dict[str, Any]:
        merged: dict[str, Any] = {}
        size = max(1, batch)
        for i in range(0, len(task_tokens), size):
            chunk = task_tokens[i : i + size]
            try:
                body = await self._post("/v1/status", {"task_tokens": ",".join(chunk)})
            except QencodeAPIError as exc:
                if exc.code == 21 and len(chunk) > 1:
                    smaller = 2 if size > 2 else 1
                    merged.update(await self._status_chunks(chunk, smaller))
                    continue
                raise
            statuses = body.get("statuses") or {}
            if isinstance(statuses, dict):
                merged.update(statuses)
        return merged

    async def status_at_url(
        self, session_token: str, status_url: str, task_token: str
    ) -> dict[str, Any]:
        """Query the per-job master ``status_url`` for the full status detail.

        ``/v1/status`` on the API base returns a compact view; the
        ``status_url`` returned by ``start_encode2`` points at the job's
        master node, whose ``/v1/status`` carries the authoritative
        per-rendition detail (output URLs, sizes, bitrates, warnings).
        Same plural ``task_tokens`` request shape and same
        ``{statuses: {token: ...}}`` envelope as ``status`` — unwrapped here.
        """
        body = await self._post_url(status_url, {"task_tokens": task_token})
        statuses = body.get("statuses") or {}
        return statuses.get(task_token, body)
