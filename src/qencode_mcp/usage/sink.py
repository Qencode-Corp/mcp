"""Where usage rows go: ClickHouse over HTTP, or nowhere (QCD-4520).

A *sink* is the narrow write boundary the emitter talks to. Two impls:

* :class:`NullSink`      — discards everything. Used when tracking is off, and
                           as a safe default so no code path ever holds ``None``.
* :class:`ClickHouseSink` — batches rows into a single ``INSERT ... FORMAT
                           JSONEachRow`` over ClickHouse's HTTP interface using
                           the ``httpx`` client we already depend on (no
                           ``clickhouse-connect`` / ``aiochclient`` — see the
                           step-1 deviation notes). ``async_insert=1`` lets the
                           server coalesce our batches with other writers.

Design rules:

* ``write`` MAY raise (network down, auth wrong, bad schema). The *emitter*
  owns the drop-and-count policy; the sink just reports failure honestly.
* One long-lived ``AsyncClient`` per sink, created lazily on first write so it
  binds to the running loop (mirrors how the rest of the codebase treats
  httpx). Closed via :meth:`aclose`.
* The sink never sees a raw token: rows are already redacted upstream
  (``instrument.py`` runs string fields through ``secrets_filter``).
"""

from __future__ import annotations

import json
import logging
import urllib.parse
from typing import Any, Protocol, runtime_checkable

import httpx

logger = logging.getLogger("qencode_mcp.usage")

_DEFAULT_PORTS = {"https": 8443, "http": 8123}


@runtime_checkable
class Sink(Protocol):
    """The write boundary the emitter depends on."""

    async def write(self, rows: list[dict[str, Any]]) -> None:
        """Persist a batch of already-serialised rows. May raise on failure."""
        ...

    async def aclose(self) -> None:
        """Release any held resources. Must be idempotent."""
        ...


class NullSink:
    """A sink that drops everything. The default when tracking is disabled."""

    async def write(self, rows: list[dict[str, Any]]) -> None:  # noqa: ARG002
        return None

    async def aclose(self) -> None:
        return None


class ClickHouseSink:
    """Insert rows into ClickHouse via its HTTP interface with ``httpx``."""

    def __init__(
        self,
        dsn: str,
        table: str,
        *,
        timeout: float = 5.0,
        async_insert: bool = True,
        verify: bool | str = True,
    ) -> None:
        parsed = urllib.parse.urlsplit(dsn)
        scheme = parsed.scheme or "https"
        host = parsed.hostname or "localhost"
        port = parsed.port or _DEFAULT_PORTS.get(scheme, 8443)
        self._endpoint = f"{scheme}://{host}:{port}/"
        self._user = parsed.username or "default"
        self._password = parsed.password or ""
        # DSN path (``/mcp_qa``) selects the per-environment database; the
        # table name may already be fully-qualified (``mcp_qa.tool_usage``),
        # so the db param is only a default for an unqualified table.
        self._database = parsed.path.lstrip("/") or None
        self._table = table
        self._timeout = timeout
        self._async_insert = async_insert
        # httpx `verify`: True/False or a path to a CA bundle. Only relevant for
        # an https endpoint; harmless for http.
        self._verify = verify
        self._client: httpx.AsyncClient | None = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self._timeout, verify=self._verify)
        return self._client

    def _params(self) -> dict[str, str]:
        params = {"query": f"INSERT INTO {self._table} FORMAT JSONEachRow"}
        if self._async_insert:
            # Server-side coalescing across writers; wait for the flush so a
            # bad-schema / auth error still surfaces to the worker (this runs
            # off the tool hot path, so the wait costs nothing user-visible).
            params["async_insert"] = "1"
            params["wait_for_async_insert"] = "1"
        if self._database:
            params["database"] = self._database
        return params

    def _headers(self) -> dict[str, str]:
        return {
            "X-ClickHouse-User": self._user,
            "X-ClickHouse-Key": self._password,
            "Content-Type": "application/json",
        }

    async def write(self, rows: list[dict[str, Any]]) -> None:
        if not rows:
            return None
        body = "\n".join(json.dumps(r, separators=(",", ":")) for r in rows).encode()
        resp = await self._get_client().post(
            self._endpoint,
            params=self._params(),
            headers=self._headers(),
            content=body,
        )
        resp.raise_for_status()
        return None

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
