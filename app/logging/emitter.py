"""Non-blocking decision log emission.

/decide enqueues a record and returns. A background task drains the queue
to the process log or, when enabled, to Pub/Sub. A full queue drops the
record instead of adding latency to the impression path.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Protocol

logger = logging.getLogger("serve_time_decisioning.decisions")


class DecisionSink(Protocol):
    async def emit(self, event: dict[str, Any]) -> None: ...


class StdoutSink:
    async def emit(self, event: dict[str, Any]) -> None:
        logger.info("decision %s", json.dumps(event, separators=(",", ":")))


class MemorySink:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def emit(self, event: dict[str, Any]) -> None:
        self.events.append(event)


class PubSubSink:
    """Lazy Pub/Sub publisher. Imported only when PUBSUB_ENABLED=true."""

    def __init__(self, project: str, topic: str) -> None:
        from google.cloud import pubsub_v1  # type: ignore[import-not-found]

        self._publisher = pubsub_v1.PublisherClient()
        self._topic_path = self._publisher.topic_path(project, topic)

    async def emit(self, event: dict[str, Any]) -> None:
        data = json.dumps(event, separators=(",", ":")).encode("utf-8")
        future = self._publisher.publish(self._topic_path, data)
        await asyncio.to_thread(future.result, 2.0)


class DecisionEmitter:
    def __init__(self, sink: DecisionSink, maxsize: int = 10_000) -> None:
        self._sink = sink
        self._queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(maxsize=maxsize)
        self._task: asyncio.Task[None] | None = None
        self.dropped = 0
        self.emitted = 0

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="decision-emitter")

    def emit_nowait(self, event: dict[str, Any]) -> None:
        try:
            self._queue.put_nowait(event)
        except asyncio.QueueFull:
            self.dropped += 1

    async def stop(self) -> None:
        if self._task is None:
            return
        await self._queue.put(None)
        await self._task
        self._task = None

    async def drain(self) -> None:
        await self._queue.join()

    async def _run(self) -> None:
        while True:
            event = await self._queue.get()
            try:
                if event is None:
                    return
                await self._sink.emit(event)
                self.emitted += 1
            except Exception:
                logger.exception("decision log emit failed")
            finally:
                self._queue.task_done()
