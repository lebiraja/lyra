"""Export round-trip: a zip of JSONL per table (user-model 7)."""

import io
import json
import zipfile

import pytest

from backend.memory.archive import ArchiveWriter, AudioWrite, SignalsWrite
from backend.memory.audio import AudioArchive
from backend.memory.export import DEFAULT_INCLUDE, GROUPS, export_zip
from tests.test_memory_fakes import Env, day

TAMIL = "எனக்கு பிரியாணி ரொம்ப பிடிக்கும்"


@pytest.fixture
def env(db) -> Env:
    return Env(db)


def read(data: bytes) -> dict[str, list[dict]]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {n.removesuffix(".jsonl"): [json.loads(line) for line in z.read(n).decode("utf-8").splitlines()] for n in z.namelist() if n.endswith(".jsonl")}


async def populate(env, audio=None):
    sid = await env.session()
    await env.turn(sid, "t1", TAMIL, "Nice", at=0, lang="ta")
    await env.turn(sid, "t2", "secret", "ok", at=1)
    await env.knowledge.apply_fact(predicate="likes", object="பிரியாணி", evidence=["t1"], canonical_key="l")
    await env.knowledge.apply_fact(predicate="likes", object="gone", evidence=["t1"], canonical_key="g")
    await env.knowledge.delete_fact(2)
    await env.knowledge.upsert_insight(kind="pattern", text="insight", evidence=["a", "b"], confidence=0.5)
    await env.knowledge.save_profile("profile text", [1])
    await ArchiveWriter(env.db, audio).apply([SignalsWrite(turn_id="t1", valence=0.3), AudioWrite(turn_id="t1", opus=b"OggS123")])
    await env.index.embed_pending()
    return sid


async def test_round_trip_matches_the_database_and_keeps_tamil_verbatim(env):
    await populate(env)
    data = await export_zip(env.db)
    tables = read(data)
    assert {"messages", "sessions", "facts", "insights", "person_profile", "turn_signals"} <= set(tables)
    db_messages = await env.rows("SELECT * FROM messages ORDER BY id")
    assert tables["messages"] == db_messages
    assert tables["messages"][0]["content"] == TAMIL
    assert [f["object"] for f in tables["facts"]] == ["பிரியாணி"]  # the deleted fact is not exported
    assert tables["person_profile"][0]["text"] == "profile text"
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert "README.txt" in z.namelist() and not any("vec" in n or "outbox" in n or "memory_items" in n for n in z.namelist())
        assert not any(n.startswith("audio/") for n in z.namelist())


async def test_soft_deleted_turns_are_not_exported(env):
    await populate(env)
    await env.db.db.execute("UPDATE messages SET deleted_at = 'x' WHERE turn_id = 't2'")
    await env.db.db.commit()
    assert {m["turn_id"] for m in read(await export_zip(env.db))["messages"]} == {"t1"}


async def test_include_selects_groups(env):
    await populate(env)
    assert set(read(await export_zip(env.db, ("archive",)))) == {t for t, _ in GROUPS["archive"]}
    assert "facts" in read(await export_zip(env.db, ("knowledge",)))
    assert set(DEFAULT_INCLUDE) == set(GROUPS)


async def test_audio_is_only_exported_when_asked(env, tmp_path):
    audio = AudioArchive(tmp_path / "audio", enabled=True)
    await populate(env, audio)
    with zipfile.ZipFile(io.BytesIO(await export_zip(env.db, ("archive", "audio"), audio))) as z:
        clips = [json.loads(line) for line in z.read("audio_clips.jsonl").decode().splitlines()]
        assert len(clips) == 1 and z.read(f"audio/{clips[0]['path']}") == b"OggS123"
    with zipfile.ZipFile(io.BytesIO(await export_zip(env.db, ("archive",), audio))) as z:
        assert "audio_clips.jsonl" not in z.namelist()
    with zipfile.ZipFile(io.BytesIO(await export_zip(env.db, ("audio",), None))) as z:
        assert z.namelist() == ["README.txt", "audio_clips.jsonl"]


async def test_unknown_group_is_rejected(env):
    with pytest.raises(ValueError):
        await export_zip(env.db, ("archive", "everything"))


async def test_empty_database_exports_empty_files(env):
    tables = read(await export_zip(env.db))
    assert tables["messages"] == [] and tables["facts"] == []
