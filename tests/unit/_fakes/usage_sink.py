"""In-memory usage sinks for tests (mirrors the FakeQencode pattern).

Lets a test assert on emitted rows without a real ClickHouse. Three flavors:

* :class:`FakeUsageSink`  — records every row it receives.
* :class:`ErrorUsageSink` — raises on ``write`` (exercises the emitter's
  drop-and-survive policy and the hook's never-raise guarantee).
* :class:`BlockingUsageSink` — blocks in ``write`` until released (proves the
  hot path does not await the sink).
"""

from __future__ import annotations

import asyncio
from typing import Any


class FakeUsageSink:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.batches: list[list[dict[str, Any]]] = []
        self.closed = False

    async def write(self, rows: list[dict[str, Any]]) -> None:
        self.batches.append(list(rows))
        self.rows.extend(rows)

    async def aclose(self) -> None:
        self.closed = True


class ErrorUsageSink:
    def __init__(self, exc: Exception | None = None) -> None:
        self._exc = exc or RuntimeError("clickhouse unreachable")
        self.closed = False

    async def write(self, rows: list[dict[str, Any]]) -> None:  # noqa: ARG002
        raise self._exc

    async def aclose(self) -> None:
        self.closed = True


class BlockingUsageSink:
    """Blocks in ``write`` until ``release()`` is called."""

    def __init__(self) -> None:
        self._gate = asyncio.Event()
        self.rows: list[dict[str, Any]] = []
        self.write_started = asyncio.Event()

    def release(self) -> None:
        self._gate.set()

    async def write(self, rows: list[dict[str, Any]]) -> None:
        self.write_started.set()
        await self._gate.wait()
        self.rows.extend(rows)

    async def aclose(self) -> None:
        self._gate.set()
