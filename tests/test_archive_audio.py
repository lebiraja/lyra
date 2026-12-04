"""Opt-in audio archive (D-48): nothing audio-like is written unless it is switched on (E31)."""

from datetime import datetime, timedelta, timezone

import pytest

from backend.memory.archive import ArchiveWriter, AudioWrite, MessageWrite
from backend.memory.audio import AudioArchive

OPUS = b"OggS\x00\x02" + b"\x01" * 64


async def _write_turn(db, audio: AudioArchive, turn_id: str = "t1") -> None:
    sid = await db.create_session()
    await ArchiveWriter(db, audio).apply(
        [
            MessageWrite(session_id=sid, role="user", content="hello", turn_id=turn_id),
            AudioWrite(turn_id=turn_id, opus=OPUS, duration_s=1.5),
        ]
    )


async def test_off_writes_no_audio_anywhere(db, tmp_path):
    audio = AudioArchive(tmp_path / "audio", enabled=False)
    await _write_turn(db, audio)
    assert not (tmp_path / "audio").exists()
    assert audio.health == "off"
    cur = await db.db.execute("SELECT COUNT(*) FROM audio_clips")
    assert (await cur.fetchone())[0] == 0
    assert OPUS not in db.path.read_bytes() and b"OggS" not in db.path.read_bytes()
    assert [p for p in tmp_path.rglob("*") if p.suffix in (".opus", ".ogg", ".wav", ".pcm")] == []
    cur = await db.db.execute("SELECT content FROM messages")
    assert (await cur.fetchone())["content"] == "hello"  # the transcript is still archived


async def test_no_audio_writer_at_all_is_also_silent(db, tmp_path):
    sid = await db.create_session()
    await ArchiveWriter(db).apply(
        [MessageWrite(session_id=sid, role="user", content="x", turn_id="t1"), AudioWrite(turn_id="t1", opus=OPUS)]
    )
    assert [p for p in tmp_path.rglob("*.opus")] == []


async def test_on_stores_opus_under_the_audio_root_only(db, tmp_path):
    audio = AudioArchive(tmp_path / "audio", enabled=True)
    await _write_turn(db, audio)
    files = [p for p in tmp_path.rglob("*.opus")]
    assert len(files) == 1 and files[0].is_relative_to(tmp_path / "audio")
    assert files[0].read_bytes() == OPUS
    now = datetime.now(timezone.utc)
    assert files[0].parent.parts[-2:] == (f"{now:%Y}", f"{now:%m}")
    cur = await db.db.execute("SELECT * FROM audio_clips")
    row = await cur.fetchone()
    assert row["turn_id"] == "t1" and row["duration_s"] == 1.5 and len(row["sha256"]) == 64
    assert (tmp_path / "audio" / row["path"]) == files[0]
    assert OPUS not in db.path.read_bytes()  # bytes never enter the database


async def test_write_failure_skips_the_clip_but_keeps_the_transcript(db, tmp_path):
    blocker = tmp_path / "audio"
    blocker.write_bytes(b"not a directory")
    audio = AudioArchive(blocker, enabled=True)
    await _write_turn(db, audio)
    assert audio.health == "degraded"
    cur = await db.db.execute("SELECT COUNT(*) FROM audio_clips")
    assert (await cur.fetchone())[0] == 0
    cur = await db.db.execute("SELECT content FROM messages")
    assert (await cur.fetchone())["content"] == "hello"


async def test_health_recovers_after_a_good_write(db, tmp_path):
    audio = AudioArchive(tmp_path / "audio", enabled=True)
    audio.degraded = True
    assert await audio.store("t1", OPUS) is not None
    assert audio.health == "ok"


async def test_unsafe_turn_ids_are_rejected(tmp_path):
    audio = AudioArchive(tmp_path / "audio", enabled=True)
    for bad in ("../x", "a/b", "", "x" * 65):
        with pytest.raises(ValueError):
            await audio.store(bad, OPUS)
    assert not (tmp_path / "audio").exists()


async def test_retention_purges_old_clips_and_keeps_transcripts(db, tmp_path):
    audio = AudioArchive(tmp_path / "audio", enabled=True, retention_days=30)
    await _write_turn(db, audio, "old")
    await _write_turn(db, audio, "new")
    old_day = (datetime.now(timezone.utc) - timedelta(days=60)).isoformat()
    await db.db.execute("UPDATE audio_clips SET created_at = ? WHERE turn_id = 'old'", (old_day,))
    await db.db.commit()
    assert await audio.purge_expired(db) == 1
    assert [p.stem for p in (tmp_path / "audio").rglob("*.opus")] == ["new"]
    cur = await db.db.execute("SELECT turn_id FROM audio_clips")
    assert [r["turn_id"] for r in await cur.fetchall()] == ["new"]
    cur = await db.db.execute("SELECT COUNT(*) FROM messages")
    assert (await cur.fetchone())[0] == 2


async def test_zero_retention_keeps_everything(db, tmp_path):
    audio = AudioArchive(tmp_path / "audio", enabled=True, retention_days=0)
    await _write_turn(db, audio)
    await db.db.execute("UPDATE audio_clips SET created_at = '2000-01-01T00:00:00+00:00'")
    await db.db.commit()
    assert await audio.purge_expired(db) == 0


async def test_delete_and_wipe(db, tmp_path):
    audio = AudioArchive(tmp_path / "audio", enabled=True)
    await _write_turn(db, audio)
    assert await audio.delete(db, "t1")
    assert not await audio.delete(db, "t1")
    assert list((tmp_path / "audio").rglob("*.opus")) == []
    await _write_turn(db, audio, "t2")
    await audio.wipe()
    assert not (tmp_path / "audio").exists()
