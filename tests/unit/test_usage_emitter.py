"""L2: background emitter — batching, drop policy, self-heal, graceful close (QCD-4520)."""

from __future__ import annotations

import asyncio

import pytest

from qencode_mcp.usage.emitter import UsageEmitter
from qencode_mcp.usage.events import UsageEvent
from tests.unit._fakes.usage_sink import (
    BlockingUsageSink,
    ErrorUsageSink,
    FakeUsageSink,
)

pytestmark = pytest.mark.unit


def _ev(n: int) -> UsageEvent:
    return UsageEvent(tool_name=f"tool-{n}")


async def test_delivers_and_batches_then_closes() -> None:
    sink = FakeUsageSink()
    em = UsageEmitter(sink, batch_size=10, flush_interval=0.2)
    for i in range(5):
        em.emit(_ev(i))
    await em.aclose()
    assert len(sink.rows) == 5
    assert len(sink.batches) == 1  # all five coalesced into one batch
    assert sink.closed is True


async def test_sink_error_drops_and_worker_survives() -> None:
    em = UsageEmitter(ErrorUsageSink(), batch_size=10, flush_interval=0.1)
    for i in range(3):
        em.emit(_ev(i))
    await asyncio.sleep(0.3)
    assert em.dropped == 3
    # Worker is still alive and keeps counting drops after a failure.
    em.emit(_ev(99))
    await asyncio.sleep(0.3)
    assert em.dropped == 4
    await em.aclose()


async def test_queue_full_drops() -> None:
    gate = BlockingUsageSink()
    em = UsageEmitter(gate, batch_size=1, flush_interval=0.1, queue_max=2)
    for i in range(20):
        em.emit(_ev(i))  # worker blocks in write; queue caps at 2 → rest dropped
    await asyncio.sleep(0.1)
    assert em.dropped > 0
    gate.release()
    em._closing = True
    await asyncio.sleep(0.1)


async def test_emit_respawns_dead_worker() -> None:
    sink = FakeUsageSink()
    em = UsageEmitter(sink, batch_size=10, flush_interval=0.2)
    em.start()
    worker = em._worker
    worker.cancel()
    with pytest.raises(asyncio.CancelledError):
        await worker
    assert em._worker.done()
    # A fresh emit must spawn a new worker and deliver.
    em.emit(_ev(1))
    em.emit(_ev(2))
    await asyncio.sleep(0.4)
    assert len(sink.rows) == 2
    await em.aclose()


async def test_emit_never_raises_on_queue_ops() -> None:
    em = UsageEmitter(FakeUsageSink(), queue_max=1)
    # Fill without a running drain (still inside the loop, worker will spawn),
    # then hammer emit — it must never raise regardless of queue state.
    for i in range(100):
        em.emit(_ev(i))  # no exception should escape
    await em.aclose()
