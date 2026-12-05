"""Batched, bounded event writer so DB writes stay off the LLM token loop (audit §3.4).

`put()` never awaits the database: it enqueues and returns. A background task drains the
queue in small batches. On overflow the oldest `assistant_delta` rows are dropped first;
other events (turn / trace / state) are never dropped.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

logger = logging.getLogger(__name__)

DROPPABLE = {"assistant_delta", "assistant_greeting_delta"}

RecordFn = Callable[..., Awaitable[Any]]


@dataclass(slots=True)
class _Item:
    session_id: str
    event_type: str
    role: str | None
    content: str | None
    metadata: dict[str, Any] | None


class EventWriter:
    def __init__(self, record: RecordFn, *, maxsize: int = 5000, flush_s: float = 0.1, batch: int = 64) -> None:
        self._record = record
        self._maxsize = maxsize
        self._flush_s = flush_s
        self._batch = batch
        self._items: deque[_Item] = deque()
        self._wake = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self.dropped = 0

    def put(
        self,
        session_id: str,
        event_type: str,
        *,
        role: str | None = None,
        content: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if len(self._items) >= self._maxsize:
            self._drop_one()
        self._items.append(_Item(session_id, event_type, role, content, metadata))
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())
        self._wake.set()

    def _drop_one(self) -> None:
        for i, it in enumerate(self._items):
            if it.event_type in DROPPABLE:
                del self._items[i]
                self.dropped += 1
                return
        # Queue is full of non-droppable events: let it grow rather than lose a trace event.

    async def _run(self) -> None:
        while True:
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=self._flush_s * 20)
            except asyncio.TimeoutError:
                if not self._items:
                    return  # idle: the task ends and is recreated on the next put()
            self._wake.clear()
            await asyncio.sleep(self._flush_s)
            await self.flush()

    async def flush(self) -> None:
        """Write everything queued now (also used at the end of a turn and at shutdown)."""
        async with self._lock:
            while self._items:
                chunk = [self._items.popleft() for _ in range(min(self._batch, len(self._items)))]
                for it in chunk:
                    try:
                        await self._record(
                            it.session_id, it.event_type, role=it.role, content=it.content, metadata=it.metadata
                        )
                    except Exception:
                        logger.debug("dropping event %s on write failure", it.event_type, exc_info=True)

    async def close(self) -> None:
        await self.flush()
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
