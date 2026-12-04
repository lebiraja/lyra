"""EventWriter: bounded batched queue, retries, hold-in-RAM, overflow policy (E29)."""

import pytest

from backend.memory.archive import ArchiveWriter, EventWrite, MessageWrite
from backend.memory.event_writer import EventWriter


class FlakyArchive:
    """Fails the first `fail` apply() calls, then records every item it is given."""

    def __init__(self, fail: int = 0) -> None:
        self.fail = fail
        self.calls = 0
        self.items: list = []

    async def apply(self, items) -> None:
        self.calls += 1
        if self.calls <= self.fail:
            raise OSError("disk full")
        self.items.extend(items)


async def _no_sleep(_: float) -> None:
    return None


def _ev(i: int, kind: str = "state_transition") -> EventWrite:
    return EventWrite(session_id="s", event_type=kind, content=str(i))


def _writer(archive, **kw) -> EventWriter:
    return EventWriter(archive, sleep=_no_sleep, **kw)


async def test_items_are_written_in_order_in_batches():
    archive = FlakyArchive()
    writer = _writer(archive, batch_size=3)
    for i in range(7):
        assert writer.enqueue(_ev(i))
    assert await writer.flush()
    assert [e.content for e in archive.items] == [str(i) for i in range(7)]
    assert archive.calls == 3 and writer.pending == 0 and writer.health == "ok"


async def test_transient_failure_is_retried_up_to_three_times():
    archive = FlakyArchive(fail=2)
    writer = _writer(archive)
    writer.enqueue(_ev(1))
    assert await writer.flush()
    assert archive.calls == 3 and len(archive.items) == 1 and writer.health == "ok"


async def test_persistent_failure_holds_rows_in_ram_and_flags_degraded():
    archive = FlakyArchive(fail=3)
    writer = _writer(archive)
    for i in range(3):
        writer.enqueue(_ev(i))
    assert not await writer.flush()
    assert writer.health == "degraded" and writer.pending == 3 and archive.items == []
    assert "disk full" in writer.last_error
    assert await writer.flush()  # disk recovered: nothing lost, order kept
    assert [e.content for e in archive.items] == ["0", "1", "2"]
    assert writer.health == "ok"


async def test_overflow_drops_assistant_deltas_first():
    writer = _writer(FlakyArchive(), max_queue=4)
    writer.enqueue(_ev(0, "assistant_delta"))
    writer.enqueue(_ev(1, "state_transition"))
    writer.enqueue(_ev(2, "assistant_delta"))
    writer.enqueue(_ev(3, "state_transition"))
    assert writer.enqueue(_ev(4, "state_transition"))
    kept = [e.content for e in writer._queue]
    assert kept == ["1", "2", "3", "4"] and writer.dropped == 1
    writer.enqueue(_ev(5))
    assert [e.content for e in writer._queue] == ["1", "3", "4", "5"]  # next delta goes too


async def test_overflow_sheds_events_before_turns_and_never_blocks():
    writer = _writer(FlakyArchive(), max_queue=3)
    turn = MessageWrite(session_id="s", role="user", content="hello", turn_id="t1")
    writer.enqueue(turn)
    writer.enqueue(_ev(1))
    writer.enqueue(_ev(2))
    assert writer.enqueue(turn.model_copy(update={"turn_id": "t2"}))
    assert [type(i).__name__ for i in writer._queue] == ["MessageWrite", "EventWrite", "MessageWrite"]
    # a queue holding only turns refuses the newcomer rather than dropping a turn
    full = _writer(FlakyArchive(), max_queue=2)
    full.enqueue(turn)
    full.enqueue(turn.model_copy(update={"turn_id": "t2"}))
    assert not full.enqueue(turn.model_copy(update={"turn_id": "t3"}))
    assert full.pending == 2 and full.dropped == 1


async def test_held_rows_stay_bounded_when_the_disk_stays_down():
    archive = FlakyArchive(fail=10**6)
    writer = _writer(archive, max_queue=5, batch_size=5)
    for i in range(5):
        writer.enqueue(_ev(i))
    assert not await writer.flush()
    writer.enqueue(_ev(99))
    assert writer.pending <= 5


async def test_background_task_flushes_and_stop_drains():
    archive = FlakyArchive()
    writer = _writer(archive)
    writer.start()
    writer.enqueue(_ev(1))
    writer.enqueue(_ev(2))
    await writer.stop()
    assert [e.content for e in archive.items] == ["1", "2"]


async def test_background_task_recovers_after_hold():
    archive = FlakyArchive(fail=3)
    writer = _writer(archive)
    writer.start()
    writer.enqueue(_ev(1))
    for _ in range(50):
        import asyncio

        await asyncio.sleep(0)
        if archive.items:
            break
    await writer.stop()
    assert len(archive.items) == 1 and writer.health == "ok"


async def test_writes_reach_the_real_archive(db):
    sid = await db.create_session()
    writer = _writer(ArchiveWriter(db))
    writer.enqueue(MessageWrite(session_id=sid, role="user", content="hello", turn_id="t1"))
    writer.enqueue(EventWrite(session_id=sid, event_type="assistant_done"))
    assert await writer.flush()
    assert [m["content"] for m in await db.get_messages(sid)] == ["hello"]


async def test_enqueue_is_synchronous_and_cheap():
    writer = _writer(FlakyArchive())
    assert writer.enqueue(_ev(1)) is True  # plain call, no await: the hot path never blocks
