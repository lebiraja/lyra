"""Rebuild every projection from the archive (make memory-rebuild)."""

import pytest

from backend.memory.rebuild import clear_derived, rebuild_memory, reindex_archive
from tests.test_memory_fakes import Env, FakeLLM, day, make_services

FACTS = {"facts": [{"predicate": "works_at", "object": "Acme", "canonical_key": "w", "source_turn_ids": ["t1"]}],
         "episode_note": "Talked about work.", "entities": [{"name": "Priya", "type": "person"}]}


@pytest.fixture
def env(db) -> Env:
    return Env(db)


async def snapshot(env):
    return {
        "facts": [(f["canonical_key"], f["object"], f["source_turn_id"]) for f in await env.knowledge.list_facts()],
        "episodes": [e["summary"] for e in await env.rows("SELECT summary FROM episodes")],
        "entities": [e["name"] for e in await env.rows("SELECT name FROM entities")],
        "items": sorted((i["kind"], i["text"]) for i in await env.rows("SELECT kind, text FROM memory_items")),
    }


async def test_rebuild_rederives_everything_from_the_archive(env, tmp_path):
    svc = await make_services(env.db, tmp_path, FakeLLM(FACTS, {}, {}))
    sid = await env.session()
    await env.turn(sid, "t1", "I work at Acme", "Nice", at=0)
    await svc.worker.on_session_end(sid)
    await svc.worker.run_once()
    before = await snapshot(env)
    assert before["facts"] and before["episodes"]

    # lose every projection, then rebuild
    await env.db.db.execute("DELETE FROM memory_items WHERE kind = 'turn'")
    await env.db.db.commit()
    svc.worker.llm.responses[:] = [FACTS, {}, {}]
    report = await rebuild_memory(env.db, svc.worker, graph=True)
    assert await snapshot(env) == before
    assert report["turns_indexed"] == 2 and report["extraction_passes"] == 1 and report["graph_rows_queued"] >= 3
    assert (await env.rows("SELECT op FROM graph_outbox ORDER BY id"))[0]["op"] == "wipe"
    assert await env.rows("SELECT 1 FROM memory_vectors") != []  # re-embedded
    assert (await env.knowledge.latest_profile())["text"].startswith("Who he is")


async def test_rebuild_walks_long_archives_window_by_window(env, tmp_path):
    svc = await make_services(env.db, tmp_path, FakeLLM(*[{}] * 10))
    sid = await env.session()
    for i in range(130):
        await env.turn(sid, f"t{i}", f"message {i}", at=i / 100)
    report = await rebuild_memory(env.db, svc.worker, graph=False)
    assert report["extraction_passes"] == 3  # windows of 60, 60 and 10 messages
    assert await svc.worker.watermark("extract", sid) == 130
    assert report["graph_rows_queued"] == 0


async def test_rebuild_stops_instead_of_spinning_when_extraction_keeps_failing(env, tmp_path):
    svc = await make_services(env.db, tmp_path, FakeLLM(*[{"facts": "bad"}] * 20))
    await env.turn(await env.session(), "t1", "x")
    report = await rebuild_memory(env.db, svc.worker, graph=False)
    assert report["extraction_passes"] == 1
    assert [d["kind"] for d in await svc.worker.dead_jobs()] == ["extract"]


async def test_rebuild_with_brain_off_keeps_derived_knowledge_and_fixes_indexes(env, tmp_path):
    svc = await make_services(env.db, tmp_path, None, brain="off")
    sid = await env.session()
    await env.turn(sid, "t1", "I work at Acme", "Nice")
    await env.knowledge.apply_fact(predicate="works_at", object="Acme", evidence=["t1"], canonical_key="w")
    await env.db.db.execute("DELETE FROM memory_items WHERE kind = 'turn'")
    await env.db.db.commit()
    report = await rebuild_memory(env.db, svc.worker, graph=False)
    assert report["turns_indexed"] == 2 and report["extraction_passes"] == 0
    assert len(await env.knowledge.list_facts()) == 1  # nothing could re-derive it, so nothing was cleared
    assert "works at Acme" in (await env.knowledge.latest_profile())["text"]


async def test_reindex_archive_repairs_stale_missing_and_deleted_rows(env):
    sid = await env.session()
    await env.turn(sid, "t1", "kept")
    await env.turn(sid, "t2", "will be deleted")
    await env.turn(sid, "t3", "missing from index")
    await env.db.db.execute("UPDATE memory_items SET text = 'stale text' WHERE ref_id = 1 AND kind = 'turn'")
    await env.db.db.execute("DELETE FROM memory_items WHERE ref_id = 3 AND kind = 'turn'")
    await env.db.db.execute("UPDATE messages SET deleted_at = 'x' WHERE turn_id = 't2'")
    await env.db.db.execute("INSERT INTO memory_items (kind, ref_id, text, created_at) VALUES ('turn', 999, 'orphan', 'x')")
    await env.db.db.commit()
    assert await reindex_archive(env.db) == 1
    items = {i["ref_id"]: i["text"] for i in await env.rows("SELECT ref_id, text FROM memory_items WHERE kind = 'turn'")}
    assert items == {1: "kept", 3: "missing from index"}
    assert await env.rows("SELECT rowid FROM fts_memory WHERE fts_memory MATCH '\"orphan\"'") == []
    assert await env.rows("SELECT rowid FROM fts_memory WHERE fts_memory MATCH '\"stale\"'") == []


async def test_clear_derived_keeps_the_archive_and_the_signals(env):
    sid = await env.session()
    await env.turn(sid, "t1", "hello", "hi")
    await env.knowledge.apply_fact(predicate="likes", object="tea", evidence=["t1"], canonical_key="l")
    await env.db.db.execute("INSERT INTO turn_signals (turn_id, created_at) VALUES ('t1', 'x')")
    await env.db.db.execute("INSERT INTO mood_daily (day) VALUES ('2026-12-01')")
    await env.db.db.commit()
    await clear_derived(env.db)
    assert await env.knowledge.list_facts() == []
    assert len(await env.rows("SELECT 1 FROM messages")) == 2 and len(await env.rows("SELECT 1 FROM turn_signals")) == 1
    assert len(await env.rows("SELECT 1 FROM mood_daily")) == 1
    assert {i["kind"] for i in await env.rows("SELECT kind FROM memory_items")} == {"turn"}
