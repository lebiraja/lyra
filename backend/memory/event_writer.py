"""Batched, bounded write queue in front of the archive (E22, E29).

`enqueue()` never blocks and never raises: the conversation must not wait on the archive.
A batch that fails 3 times is held in RAM (up to `max_queue` items) and retried later while
`health` reads `degraded`. When the queue overflows, `assistant_delta` events are shed first
(the full reply is still written as a message), then other events; turns, signals and audio
are only refused when nothing else is left to shed.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Literal

from backend.memory.archive import ArchiveWriter, EventWrite, WriteItem

logger = logging.getLogger(__name__)


class EventWriter:
    def __init__(
        self,
        archive: ArchiveWriter,
        *,
        max_queue: int = 5000,
        batch_size: int = 100,
        retries: int = 3,
        retry_delay_s: float = 0.2,
        hold_retry_s: float = 5.0,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.archive = archive
        self.max_queue = max_queue
        self.batch_size = batch_size
        self.retries = retries
        self.retry_delay_s = retry_delay_s
        self.hold_retry_s = hold_retry_s
        self._sleep = sleep
        self._queue: deque[WriteItem] = deque()
        self._wake = asyncio.Event()
        self._drain_lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self._closing = False
        self.degraded = False
        self.dropped = 0
        self.last_error: str | None = None

    @property
    def health(self) -> Literal["ok", "degraded"]:
        return "degraded" if self.degraded else "ok"

    @property
    def pending(self) -> int:
        return len(self._queue)

    def enqueue(self, item: WriteItem) -> bool:
        """Queue a write. Returns False only if the item had to be refused (queue full of turns)."""
        accepted = True
        if len(self._queue) >= self.max_queue and not self._shed():
            self.dropped += 1
            accepted = False
        if accepted:
            self._queue.append(item)
            self._wake.set()
        return accepted

    def _shed(self) -> bool:
        for is_victim in (_is_delta, _is_event):
            for index, queued in enumerate(self._queue):
                if is_victim(queued):
                    del self._queue[index]
                    self.dropped += 1
                    return True
        return False

    def start(self) -> None:
        self._closing = False
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        """Flush what can be flushed, then end the worker."""
        self._closing = True
        self._wake.set()
        if self._task is not None:
            await self._task
            self._task = None

    async def flush(self) -> bool:
        """Write everything queued now; False if the archive is failing (items stay queued)."""
        return await self._drain()

    async def _run(self) -> None:
        while not self._closing:
            await self._wake.wait()
            self._wake.clear()
            if not await self._drain() and not self._closing:
                await self._sleep(self.hold_retry_s)
                self._wake.set()
        await self._drain()

    async def _drain(self) -> bool:
        async with self._drain_lock:
            while self._queue:
                batch = [self._queue.popleft() for _ in range(min(self.batch_size, len(self._queue)))]
                try:
                    await self._write_with_retries(batch)
                except Exception as exc:
                    self.last_error = repr(exc)
                    self.degraded = True
                    self._queue.extendleft(reversed(batch))
                    while len(self._queue) > self.max_queue and self._shed():
                        pass
                    logger.error("archive write failed; holding %d items in RAM", len(self._queue))
                    return False
                self.degraded = False
            return True

    async def _write_with_retries(self, batch: list[WriteItem]) -> None:
        for attempt in range(1, self.retries + 1):
            try:
                await self.archive.apply(batch)
                return
            except Exception:
                if attempt == self.retries:
                    raise
                await self._sleep(self.retry_delay_s * attempt)


def _is_delta(item: WriteItem) -> bool:
    return isinstance(item, EventWrite) and item.event_type == "assistant_delta"


def _is_event(item: WriteItem) -> bool:
    return isinstance(item, EventWrite)
