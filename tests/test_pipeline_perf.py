"""P0 hygiene: batched event writes and producer/consumer TTS (audit §3.4, §3.5)."""

import asyncio
import time

from backend.core.event_writer import EventWriter
from tests.conftest import FakeLLM, FakeTTS


async def test_event_writer_records_everything_in_order():
    rows: list[tuple[str, str | None]] = []

    async def record(session_id, event_type, *, role=None, content=None, metadata=None):
        rows.append((event_type, content))

    w = EventWriter(record, flush_s=0.01)
    for i in range(10):
        w.put("s", "assistant_delta", role="assistant", content=str(i))
    await w.close()
    assert rows == [("assistant_delta", str(i)) for i in range(10)]


async def test_event_writer_drops_deltas_first_on_overflow():
    rows: list[str] = []

    async def record(session_id, event_type, *, role=None, content=None, metadata=None):
        rows.append(event_type)

    w = EventWriter(record, maxsize=3, flush_s=10)
    w.put("s", "turn_started")
    w.put("s", "assistant_delta", content="a")
    w.put("s", "assistant_delta", content="b")
    w.put("s", "assistant_done")  # full: drops the oldest delta, never turn/trace events
    await w.close()
    assert "turn_started" in rows and "assistant_done" in rows
    assert w.dropped == 1


async def test_deltas_still_recorded_after_a_turn(make_pipeline, db):
    pipeline = make_pipeline(llm=FakeLLM(deltas=["One. ", "Two."]))
    sid = await pipeline.set_session(None)
    await pipeline.handle_text("hi")
    await pipeline._turn_task
    types = [e["event_type"] for e in await db.get_events(sid)]
    assert types.count("assistant_delta") == 2
    assert types.index("assistant_done") > max(i for i, t in enumerate(types) if t == "assistant_delta")


class SlowTTS(FakeTTS):
    def synthesize(self, text: str, language: str = "en") -> bytes:
        time.sleep(0.15)
        return super().synthesize(text, language)


async def test_llm_streaming_does_not_wait_for_tts(make_pipeline, collector):
    """All deltas reach the client long before the slow TTS has finished the sentences."""
    pipeline = make_pipeline(
        llm=FakeLLM(deltas=["First sentence here. ", "Second sentence here. ", "Third sentence here."]),
        tts=SlowTTS(),
    )
    await pipeline.set_session(None)
    t0 = time.perf_counter()
    await pipeline.handle_text("hi")
    seen_all_deltas_at = None
    while not pipeline._turn_task.done():
        if seen_all_deltas_at is None and len(collector.events("assistant_delta")) == 3:
            seen_all_deltas_at = time.perf_counter() - t0
        await asyncio.sleep(0.01)
    total = time.perf_counter() - t0
    assert seen_all_deltas_at is not None and seen_all_deltas_at < total - 0.2
    assert len(collector.audio) == 3  # still spoken, in order
