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
    ) -> dict[str, Any]:
        if "query" in query and isinstance(query["query"], dict):
            wrapped = query
        else:
            wrapped = {"query": query}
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
