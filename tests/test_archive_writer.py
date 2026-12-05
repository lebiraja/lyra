"""ArchiveWriter: per-turn archive rows, signals, observations (user-model 3-4)."""

import json

import pytest

from backend.memory.archive import (
    ArchiveWriter,
    EventWrite,
    MessageWrite,
    ObservationWrite,
    SignalsWrite,
)

TAMIL = "எனக்கு பிரியாணி ரொம்ப பிடிக்கும்"


async def _rows(db, sql, *params):
    cur = await db.db.execute(sql, params)
    return [dict(r) for r in await cur.fetchall()]


async def test_turn_is_archived_verbatim_with_all_columns(db):
    sid = await db.create_session()
    await ArchiveWriter(db).apply(
        [
            MessageWrite(session_id=sid, role="user", content=TAMIL, turn_id="t1", lang="ta",
                         lang_ratio=1.0, input_mode="voice", started_at="2026-12-01T10:00:00",
                         ended_at="2026-12-01T10:00:03", importance=4),
            MessageWrite(session_id=sid, role="assistant", content="Sure, I will remember.", turn_id="t1",
                         spoken_text="Sure, I will", interrupted=True, route="reflex", lang="en"),
        ]
    )
    rows = await _rows(db, "SELECT * FROM messages ORDER BY id")
    assert [r["role"] for r in rows] == ["user", "assistant"]
    assert rows[0]["content"] == TAMIL and rows[0]["lang"] == "ta" and rows[0]["input_mode"] == "voice"
    assert rows[0]["importance"] == 4 and rows[0]["interrupted"] == 0
    assert rows[1]["spoken_text"] == "Sure, I will" and rows[1]["interrupted"] == 1
    assert rows[1]["route"] == "reflex" and {r["turn_id"] for r in rows} == {"t1"}
    assert (await db.list_sessions())[0]["title"] == TAMIL[:60]
    assert [m["role"] for m in await db.get_messages(sid)] == ["user", "assistant"]


async def test_archived_turns_are_searchable_immediately(db):
    sid = await db.create_session()
    await ArchiveWriter(db).apply([MessageWrite(session_id=sid, role="user", content=TAMIL, turn_id="t1")])
    hits = await _rows(db, "SELECT rowid FROM fts_memory WHERE fts_memory MATCH '\"பிரியாணி\"'")
    assert len(hits) == 1


async def test_same_turn_written_twice_updates_in_place(db):
    sid = await db.create_session()
    writer = ArchiveWriter(db)
    await writer.apply([MessageWrite(session_id=sid, role="assistant", content="Hel", turn_id="t1")])
    await writer.apply([MessageWrite(session_id=sid, role="assistant", content="Hello there", turn_id="t1",
                                     spoken_text="Hello", interrupted=True)])
    rows = await _rows(db, "SELECT content, spoken_text, interrupted FROM messages")
    assert rows == [{"content": "Hello there", "spoken_text": "Hello", "interrupted": 1}]
    assert len(await _rows(db, "SELECT 1 FROM memory_items WHERE kind = 'turn'")) == 1


async def test_signals_and_observations_and_events(db):
    sid = await db.create_session()
    await ArchiveWriter(db).apply(
        [
            SignalsWrite(turn_id="t1", voice_emotion={"sad": 0.41}, valence=-0.3, arousal=0.2,
                         speech_rate_wpm=120.0, face_affect={"neutral": 0.8}, attention=0.9, present=1.0),
            SignalsWrite(turn_id="t1", valence=0.5),  # replace, not duplicate
            ObservationWrite(session_id=sid, kind="scene", text="at desk, dim room", data={"objects": ["mug"]}),
            EventWrite(session_id=sid, event_type="assistant_delta", role="assistant", content="Hi",
                       metadata={"message_type": "delta"}),
        ]
    )
    sig = await _rows(db, "SELECT * FROM turn_signals")
    assert len(sig) == 1 and sig[0]["valence"] == 0.5 and sig[0]["voice_emotion_json"] is None
    obs = await _rows(db, "SELECT * FROM observations")
    assert obs[0]["text"] == "at desk, dim room" and json.loads(obs[0]["json"]) == {"objects": ["mug"]}
    events = await db.get_events(sid)
    assert events[-1]["event_type"] == "assistant_delta" and events[-1]["message_type"] == "delta"


async def test_batch_is_atomic(db):
    sid = await db.create_session()
    with pytest.raises(Exception):
        await ArchiveWriter(db).apply(
            [
                MessageWrite(session_id=sid, role="user", content="ok", turn_id="t1"),
                MessageWrite(session_id="no-such-session", role="user", content="bad", turn_id="t2"),
            ]
        )
    assert await _rows(db, "SELECT 1 FROM messages") == []
    assert await _rows(db, "SELECT 1 FROM memory_items WHERE kind = 'turn'") == []
    # the connection is usable afterwards
    await ArchiveWriter(db).apply([MessageWrite(session_id=sid, role="user", content="fine", turn_id="t3")])
    assert len(await _rows(db, "SELECT 1 FROM messages")) == 1


async def test_importance_is_validated():
    with pytest.raises(ValueError):
        MessageWrite(session_id="s", role="user", content="x", turn_id="t", importance=11)


async def test_legacy_add_message_fills_archive_columns(db):
    sid = await db.create_session()
    await db.add_message(sid, "user", "hi", metadata={"turn_id": "t9", "lang": "en", "input_mode": "text"})
    await db.add_message(sid, "assistant", "hello")
    rows = await _rows(db, "SELECT turn_id, lang, input_mode FROM messages ORDER BY id")
    assert rows[0] == {"turn_id": "t9", "lang": "en", "input_mode": "text"}
    assert rows[1]["turn_id"]  # generated, never NULL


async def test_soft_deleted_turns_are_hidden_from_history(db):
    sid = await db.create_session()
    await db.add_message(sid, "user", "secret")
    await db.db.execute("UPDATE messages SET deleted_at = 'now'")
    await db.db.commit()
    assert await db.get_messages(sid) == []
    assert (await db.list_sessions())[0]["message_count"] == 0


async def test_transaction_serialises_with_legacy_writers(db):
    import asyncio

    sid = await db.create_session()

    async def legacy() -> None:
        for i in range(10):
            await db.add_message(sid, "user", f"legacy {i}")

    async def batch() -> None:
        for i in range(10):
            await ArchiveWriter(db).apply([MessageWrite(session_id=sid, role="user", content=f"b{i}", turn_id=f"b{i}")])

    await asyncio.gather(legacy(), batch())
    assert len(await _rows(db, "SELECT 1 FROM messages")) == 20
