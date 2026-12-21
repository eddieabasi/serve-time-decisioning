import asyncio

from app.logging.emitter import DecisionEmitter, MemorySink


async def test_emit_nowait_does_not_wait_for_slow_sink() -> None:
    class SlowSink(MemorySink):
        async def emit(self, event: dict) -> None:
            await asyncio.sleep(0.05)
            await super().emit(event)

    sink = SlowSink()
    emitter = DecisionEmitter(sink)
    emitter.start()
    started = asyncio.get_running_loop().time()
    emitter.emit_nowait({"request_id": "req_log"})
    elapsed = asyncio.get_running_loop().time() - started
    assert elapsed < 0.02
    await emitter.drain()
    assert sink.events == [{"request_id": "req_log"}]
    await emitter.stop()


async def test_full_queue_drops_instead_of_blocking() -> None:
    sink = MemorySink()
    emitter = DecisionEmitter(sink, maxsize=1)
    emitter.emit_nowait({"n": 1})
    emitter.emit_nowait({"n": 2})
    assert emitter.dropped == 1
