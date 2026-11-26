"""Bounded, non-blocking background writer for usage events (QCD-4520).

The load-bearing guarantee (spec "Hard requirement"): recording an event must
never block, add latency to the tool response path, or raise. :meth:`emit` is
a synchronous, fire-and-forget enqueue; a single background task drains the
queue, batches, and hands each batch to the :class:`~.sink.Sink`.

Failure / backpressure policy:

* Queue full → drop the event and bump :attr:`dropped` (rate-limited log).
* Sink raises (CH down / auth / schema) → drop the whole batch, bump
  :attr:`dropped`, keep the worker alive. Telemetry must never take the
  server down with it.

Self-healing: :meth:`emit` (re)spawns the worker if it is missing or has
died, so a transient crash or a call before :meth:`start` still recovers on
the next event. Ordering/at-least-once is best-effort — dedup, if ever
wanted, is via ``event_id`` downstream.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from .sink import Sink


class JsonRow(Protocol):
    """Anything the writer can serialise into ``tool_usage``."""

    def to_json_row(self) -> dict[str, Any]: ...

logger = logging.getLogger("qencode_mcp.usage")

# Woken-up-to-flush / shutdown marker pushed onto the queue.
_SHUTDOWN = object()

# Minimum seconds between "events dropped" / "sink error" log lines, so a
# sustained outage produces a trickle of logs, not a flood.
_LOG_INTERVAL_S = 60.0


class UsageEmitter:
    """Owns the event queue and the single background writer task."""

    def __init__(
        self,
        sink: Sink,
        *,
        batch_size: int = 100,
        flush_interval: float = 5.0,
        queue_max: int = 10_000,
    ) -> None:
        self._sink = sink
        self._batch_size = max(1, batch_size)
        self._flush_interval = max(0.1, flush_interval)
        self._queue: asyncio.Queue[object] = asyncio.Queue(maxsize=max(1, queue_max))
        self._worker: asyncio.Task[None] | None = None
        self._closing = False
        self._dropped = 0
        self._last_drop_log = 0.0
        self._last_error_log = 0.0

    # -- hot path -----------------------------------------------------------

    def emit(self, event: JsonRow) -> None:
        """Enqueue an event. Synchronous, never raises, never blocks.

        Called from the tool hot path (the ``call_tool`` hook), so it must be
        cheap: a single ``put_nowait`` plus a liveness check on the worker.
        """
        if self._closing:
            return
        try:
            self._queue.put_nowait(event)
        except asyncio.QueueFull:
            self._record_drop(1)
            return
        except Exception:  # pragma: no cover - defensive; queue ops shouldn't raise
            return
        self._ensure_worker()

    # -- lifecycle ----------------------------------------------------------

    def start(self) -> None:
        """Ensure the background worker is running (idempotent)."""
        self._closing = False
        self._ensure_worker()

    async def aclose(self) -> None:
        """Stop accepting events, drain what's queued, then close the sink."""
        self._closing = True
        worker = self._worker
        if worker is not None and not worker.done():
            # Wake the worker if it's blocked waiting for the first item.
            with contextlib.suppress(asyncio.QueueFull):
                self._queue.put_nowait(_SHUTDOWN)
            with contextlib.suppress(asyncio.CancelledError):
                await worker
        self._worker = None
        try:
            await self._sink.aclose()
        except Exception as exc:  # pragma: no cover - best-effort cleanup
            logger.warning("usage sink close failed: %s", type(exc).__name__)

    @property
    def dropped(self) -> int:
        """Total events dropped (queue-full + sink failures). Exposed for metrics."""
        return self._dropped

    @property
    def queued(self) -> int:
        return self._queue.qsize()

    # -- internals ----------------------------------------------------------

    def _ensure_worker(self) -> None:
        if self._worker is not None and not self._worker.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # No loop yet (e.g. emit before the server started). The next emit
            # inside the loop will spawn the worker; queued items are retained.
            return
        self._worker = loop.create_task(self._run())

    async def _run(self) -> None:
        while True:
            batch = await self._collect_batch()
            if batch:
                await self._flush(batch)
            if self._closing and self._queue.empty():
                break

    async def _collect_batch(self) -> list[JsonRow]:
        """Wait up to ``flush_interval`` for the first event, then grab ready ones."""
        batch: list[JsonRow] = []
        try:
            first = await asyncio.wait_for(self._queue.get(), timeout=self._flush_interval)
        except asyncio.TimeoutError:
            return batch
        if first is not _SHUTDOWN:
            batch.append(first)  # type: ignore[arg-type]
        while len(batch) < self._batch_size:
            try:
                item = self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if item is _SHUTDOWN:
                continue
            batch.append(item)  # type: ignore[arg-type]
        return batch

    async def _flush(self, batch: list[JsonRow]) -> None:
        rows = []
        for event in batch:
            try:
                rows.append(event.to_json_row())
            except Exception:  # pragma: no cover - a bad event must not sink the batch
                self._record_drop(1)
        if not rows:
            return
        try:
            await self._sink.write(rows)
        except Exception as exc:
            self._record_drop(len(rows))
            self._record_error(exc)

    def _record_drop(self, n: int) -> None:
        self._dropped += n
        now = time.monotonic()
        if now - self._last_drop_log >= _LOG_INTERVAL_S:
            self._last_drop_log = now
            logger.warning("usage events dropped (total=%d)", self._dropped)

    def _record_error(self, exc: Exception) -> None:
        now = time.monotonic()
        if now - self._last_error_log >= _LOG_INTERVAL_S:
            self._last_error_log = now
            # Type name only — never the message, which could echo a row/URL.
            logger.warning("usage sink write failed: %s", type(exc).__name__)
