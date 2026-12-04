"""Delete / forget / correct with propagation (full coverage: every data mutation, E32)."""

import json

import pytest

from backend.memory.archive import AudioWrite, SignalsWrite
from backend.memory.forget import MemoryAdmin
from backend.memory.search import HybridSearch
from backend.memory.audio import AudioArchive
from tests.test_memory_fakes import Env, FakeLLM, day, make_services

OPUS = b"OggS" + b"\x00" * 32


@pytest.fixture
def env(db) -> Env:
    return Env(db)


@pytest.fixture
def admin(env, tmp_path) -> MemoryAdmin:
    return MemoryAdmin(env.db, env.knowledge, AudioArchive(tmp_path / "audio", enabled=True))


async def rows(env, sql, *p):
    return await env.rows(sql, *p)


async def seed(env, admin):
    """t1 is the turn we delete; t2/t3 are bystanders sharing some derived rows with it."""
    k = env.knowledge
    sid = await env.session()
    await env.turn(sid, "t1", "I work at Acme and my sister Priya is a doctor", "Nice.", at=0)
    await env.turn(sid, "t2", "Priya got a job", "Good", at=1)
    await env.turn(sid, "t3", "unrelated", "ok", at=2)
    await k.apply_fact(predicate="works_at", object="Acme", evidence=["t1"], canonical_key="sole")          # sole t1
    await k.apply_fact(predicate="likes", object="tea", evidence=["t1"], canonical_key="multi")             # t1 + t2
    await k.apply_fact(predicate="likes", object="tea", evidence=["t2"], canonical_key="multi")
    await k.apply_fact(predicate="likes", object="rain", evidence=["t3"], canonical_key="other")            # untouched
    await k.add_episode(session_id=sid, started_at=day(0), ended_at=day(0), summary="Intro chat", mood=None, lang="en", people=[], topics=[], evidence=["t1"])
    await k.add_episode(session_id=sid, started_at=day(0), ended_at=day(1), summary="Two days", mood=None, lang="en", people=[], topics=[], evidence=["t1", "t2"])
    await k.upsert_insight(kind="pattern", text="Two-turn insight", evidence=["t1", "t2"], confidence=0.5)
    await k.upsert_insight(kind="pattern", text="Three-turn insight", evidence=["t1", "t2", "t3"], confidence=0.5)
    await k.upsert_routine(name="solo routine", schedule={}, evidence=["t1"], confidence=0.5)
    await k.upsert_routine(name="shared routine", schedule={}, evidence=["t1", "t2"], confidence=0.5)
    await k.add_open_loop(text="loop from t1", kind="plan", due_at=None, entity_ids=[], source_turn_id="t1")
    await k.add_open_loop(text="loop from t2", kind="plan", due_at=None, entity_ids=[], source_turn_id="t2")
    await k.add_lyra_self(statement="said at t1", topic=None, said_at=day(0), turn_id="t1")
    await k.add_lyra_self(statement="said at t2", topic=None, said_at=day(1), turn_id="t2")
    await env.index.embed_pending()
    from backend.memory.archive import ArchiveWriter

    await ArchiveWriter(env.db, admin.audio).apply([
        SignalsWrite(turn_id="t1", valence=0.1), SignalsWrite(turn_id="t2", valence=0.2),
        AudioWrite(turn_id="t1", opus=OPUS), AudioWrite(turn_id="t2", opus=OPUS),
    ])
    return sid


async def test_single_vs_multi_source_propagation(env, admin):
    await seed(env, admin)
    await env.db.db.execute("DELETE FROM graph_outbox")
    await env.db.db.commit()
    assert await admin.delete_turn("t1") == "purged"

    assert await rows(env, "SELECT 1 FROM messages WHERE turn_id = 't1'") == []
    assert {r["turn_id"] for r in await rows(env, "SELECT turn_id FROM messages")} == {"t2", "t3"}
    facts = {r["object"]: r for r in await rows(env, "SELECT * FROM facts")}
    assert set(facts) == {"tea", "rain"}  # the sole-source 'Acme' fact is gone
    assert json.loads(facts["tea"]["evidence_json"]) == ["t2"] and facts["tea"]["source_turn_id"] == "t2"
    assert [e["summary"] for e in await rows(env, "SELECT summary FROM episodes")] == ["Two days"]
    assert json.loads((await rows(env, "SELECT evidence_json FROM episodes"))[0]["evidence_json"]) == ["t2"]
    assert [i["text"] for i in await rows(env, "SELECT text FROM insights")] == ["Three-turn insight"]  # < 2 evidence: dropped
    assert json.loads((await rows(env, "SELECT evidence_json FROM insights"))[0]["evidence_json"]) == ["t2", "t3"]
    routines = {r["name"]: json.loads(r["evidence_json"]) for r in await rows(env, "SELECT * FROM routines")}
    assert routines == {"shared routine": ["t2"]}
    assert [r["text"] for r in await rows(env, "SELECT text FROM open_loops")] == ["loop from t2"]
    assert [r["statement"] for r in await rows(env, "SELECT statement FROM lyra_self")] == ["said at t2"]
    assert [r["turn_id"] for r in await rows(env, "SELECT turn_id FROM turn_signals")] == ["t2"]
    assert [r["turn_id"] for r in await rows(env, "SELECT turn_id FROM audio_clips")] == ["t2"]
    assert [p.stem for p in (admin.audio.root).rglob("*.opus")] == ["t2"]


async def test_search_vectors_and_graph_forget_the_turn_too(env, admin):
    await seed(env, admin)
    await admin.delete_turn("t1")
    items = await rows(env, "SELECT kind, text FROM memory_items")
    assert not any("Acme" in i["text"] or "Intro chat" in i["text"] or "Two-turn" in i["text"] for i in items)
    assert len(await rows(env, "SELECT 1 FROM memory_vectors")) == len(items)  # no orphan vectors
    hits = await HybridSearch(env.db, env.embedder, env.vectors).archive_search("Acme", mode="fts")
    assert hits == []
    outbox = {(r["op"], r["entity"]) for r in await rows(env, "SELECT op, entity FROM graph_outbox")}
    assert ("delete", "fact") in outbox and ("delete", "episode") in outbox and ("delete", "open_loop") in outbox
    fts = await rows(env, "SELECT rowid FROM fts_memory WHERE fts_memory MATCH '\"Acme\"'")
    assert fts == []


async def test_a_soft_deleted_turn_is_hidden_everywhere_before_the_purge(env, admin):
    sid = await seed(env, admin)
    assert await admin.delete_turn("t1", purge=False) == "pending_purge"
    assert [m["content"] for m in await env.db.get_messages(sid)][0] == "Priya got a job"
    assert await admin.get_turn("t1") is None
    assert await rows(env, "SELECT 1 FROM memory_items WHERE kind = 'turn' AND text LIKE '%Acme%'") == []
    assert len(await rows(env, "SELECT 1 FROM messages WHERE turn_id = 't1' AND deleted_at IS NOT NULL")) == 2
    ctx = await HybridSearch(env.db, env.embedder, env.vectors).retrieve_for_prompt("Acme sister Priya doctor")
    assert not any("sister Priya is a doctor" in line for line in ctx.lines)
    assert (await env.db.list_sessions())[0]["message_count"] == 4  # t2 + t3 only


async def test_failed_purge_stays_hidden_changes_nothing_and_retries(env, admin, monkeypatch):
    await seed(env, admin)
    real = admin._strip_turn
    calls = []

    async def failing(con, turn_id):
        calls.append(turn_id)
        await real(con, turn_id)  # does real work first, then fails: must roll back
        raise OSError("disk I/O")

    monkeypatch.setattr(admin, "_strip_turn", failing)
    before = {t: len(await rows(env, f"SELECT 1 FROM {t}")) for t in ("facts", "episodes", "insights", "open_loops", "lyra_self", "turn_signals")}
    assert await admin.delete_turn("t1") == "pending_purge"
    assert await admin.purge_deleted() == 0
    after = {t: len(await rows(env, f"SELECT 1 FROM {t}")) for t in before}
    assert after == before  # per-turn transaction rolled back
    assert len(await rows(env, "SELECT 1 FROM messages WHERE turn_id = 't1'")) == 2  # row kept, still soft-deleted
    assert await admin.get_turn("t1") is None and await rows(env, "SELECT 1 FROM memory_items WHERE kind='turn' AND text LIKE '%Acme%'") == []
    monkeypatch.setattr(admin, "_strip_turn", real)
    assert await admin.purge_deleted() == 1
    assert await rows(env, "SELECT 1 FROM messages WHERE turn_id = 't1'") == []
    assert len(await rows(env, "SELECT 1 FROM facts")) == 2


async def test_delete_missing_turn_and_double_delete(env, admin):
    assert await admin.delete_turn("nope") == "missing"
    await env.turn(await env.session(), "t1", "x", "y")
    assert await admin.delete_turn("t1") == "purged"
    assert await admin.delete_turn("t1") == "missing"
    assert await admin.purge_turn("t1") is True  # nothing left: a no-op
    assert await admin.purge_deleted() == 0


async def test_forget_last_turn_removes_it_and_what_was_learnt(env, admin):
    await seed(env, admin)
    assert await admin.forget_last_turn() == "t3"
    assert {r["turn_id"] for r in await rows(env, "SELECT turn_id FROM messages")} == {"t1", "t2"}
    assert [f["object"] for f in await rows(env, "SELECT object FROM facts WHERE canonical_key = 'other'")] == []


async def test_forget_last_turn_with_an_empty_archive(env, admin):
    assert await admin.forget_last_turn() is None


# ---- correcting a transcript ----

async def test_correcting_a_transcript_reextracts_it(env, tmp_path):
    svc = await make_services(env.db, tmp_path, FakeLLM({"facts": [
        {"predicate": "works_at", "object": "Beta", "canonical_key": "w", "source_turn_ids": ["t1"]}]}))
    sid = await env.session()
    await env.turn(sid, "t1", "I work at Acme", "Nice")
    await env.turn(sid, "t2", "later turn", "ok")
    await svc.knowledge.apply_fact(predicate="works_at", object="Acme", evidence=["t1"], canonical_key="w")
    await svc.index.embed_pending()

    turn = await svc.admin.correct_turn("t1", "I work at Beta")
    assert turn["messages"][0]["content"] == "I work at Beta" and turn["messages"][0]["edited_at"]
    assert await svc.knowledge.list_facts() == []  # derived from the old text: dropped
    assert (await env.rows("SELECT text FROM memory_items WHERE kind = 'turn' AND ref_id = 1"))[0]["text"] == "I work at Beta"
    assert await env.rows("SELECT 1 FROM memory_vectors v JOIN memory_items m ON m.id = v.item_id WHERE m.kind = 'turn' AND m.ref_id = 1") == []
    [job] = await env.rows("SELECT * FROM memory_jobs WHERE kind = 'extract'")
    assert json.loads(job["payload_json"]) == {"session_id": sid, "after_id": 0, "until_id": 2, "trigger": "session_end"}

    await svc.worker.run_once()
    assert [f["object"] for f in await svc.knowledge.list_facts()] == ["Beta"]
    llm_turns = svc.worker.llm.payload()["turns"]
    assert [t["turn_id"] for t in llm_turns] == ["t1", "t1"]  # only the corrected turn was re-sent
    assert await svc.worker.watermark("extract", sid) == 0  # a correction never moves the watermark


async def test_correcting_without_a_brain_just_edits(env, tmp_path):
    svc = await make_services(env.db, tmp_path, None)
    await env.turn(await env.session(), "t1", "I work at Acme", "Nice")
    assert (await svc.admin.correct_turn("t1", "x"))["messages"][0]["content"] == "x"
    assert await env.rows("SELECT 1 FROM memory_jobs") == []
    assert await svc.admin.correct_turn("t1", "x", role="assistant") is not None
    assert await svc.admin.correct_turn("ghost", "x") is None


async def test_correcting_a_deleted_turn_is_refused(env, admin):
    await env.turn(await env.session(), "t1", "x", "y")
    await admin.delete_turn("t1", purge=False)
    assert await admin.correct_turn("t1", "z") is None


async def test_get_turn_shows_signals_observations_and_derived_items(env, admin):
    sid = await seed(env, admin)
    from backend.memory.archive import ArchiveWriter, ObservationWrite

    await ArchiveWriter(env.db).apply([
        ObservationWrite(session_id=sid, at=day(0), kind="scene", text="at desk"),
        ObservationWrite(session_id=sid, at=day(30), kind="scene", text="far away"),
    ])
    turn = await admin.get_turn("t1")
    assert [m["role"] for m in turn["messages"]] == ["user", "assistant"]
    assert turn["signals"]["valence"] == 0.1 and [o["text"] for o in turn["observations"]] == ["at desk"]
    assert {f["object"] for f in turn["derived"]["facts"]} == {"Acme", "tea"}
    assert [e["summary"] for e in turn["derived"]["episodes"]] == ["Intro chat", "Two days"]
    assert turn["derived"]["open_loops"][0]["text"] == "loop from t1" and turn["derived"]["lyra_self"][0]["statement"] == "said at t1"
    assert len(turn["derived"]["insights"]) == 2
    assert await admin.get_turn("ghost") is None


# ---- forget a person ----

async def test_forget_person_removes_everything_about_them_and_redacts_the_name(env, admin):
    k = env.knowledge
    priya = await k.get_or_create_entity("Priya", "person", ["தங்கை"])
    arun = await k.get_or_create_entity("Arun", "person")
    await k.apply_fact(predicate="sister_is", object="Priya", evidence=["t1"], canonical_key="s")
    await k.apply_fact(subject="Priya", predicate="works_as", object="doctor", evidence=["t1"], canonical_key="d")
    await k.apply_fact(subject="Arun", predicate="works_as", object="pilot", evidence=["t1"], canonical_key="a")
    await k.apply_fact(subject="Priya", predicate="knows", object="Arun", evidence=["t1"], canonical_key="k")
    await k.add_open_loop(text="call Priya", kind="plan", due_at=None, entity_ids=[priya], source_turn_id="t1")
    await k.add_open_loop(text="call Arun", kind="plan", due_at=None, entity_ids=[arun], source_turn_id="t1")
    await k.upsert_insight(kind="social", text="Talks about priya a lot and தங்கை too", evidence=["a", "b"], confidence=0.5)
    await k.add_episode(session_id=None, started_at=None, ended_at=None, summary="Met Priya for lunch", mood=None, lang="en",
                        people=["Priya", "Arun"], topics=[], evidence=["t1"])
    await k.upsert_topic(label="family", entity_ids=[priya, arun], seen_at=day(0))
    await env.db.db.execute("DELETE FROM graph_outbox")
    await env.db.db.commit()

    counts = await admin.forget_person(priya)
    assert counts == {"facts": 3, "open_loops": 1, "redacted": 2}
    assert [e["name"] for e in await rows(env, "SELECT name FROM entities")] == ["Arun"]
    assert [f["object"] for f in await rows(env, "SELECT object FROM facts")] == ["pilot"]
    assert await rows(env, "SELECT 1 FROM edges") == []
    assert [loop["text"] for loop in await rows(env, "SELECT text FROM open_loops")] == ["call Arun"]
    assert (await rows(env, "SELECT text FROM insights"))[0]["text"] == "Talks about someone a lot and someone too"
    episode = (await rows(env, "SELECT summary, people_json FROM episodes"))[0]
    assert episode["summary"] == "Met someone for lunch" and json.loads(episode["people_json"]) == ["Arun"]
    assert json.loads((await rows(env, "SELECT entity_ids_json FROM topics"))[0]["entity_ids_json"]) == [arun]
    texts = " ".join(i["text"] for i in await rows(env, "SELECT text FROM memory_items"))
    assert "Priya" not in texts and "doctor" not in texts and "தங்கை" not in texts
    outbox = {(r["op"], r["entity"]) for r in await rows(env, "SELECT op, entity FROM graph_outbox")}
    assert {("delete", "entity"), ("delete", "fact"), ("delete", "open_loop")} <= outbox
    assert await admin.forget_person(priya) is None


# ---- forget everything ----

async def _populate_everything(env, admin):
    sid = await seed(env, admin)
    k = env.knowledge
    await k.save_style({"a": 1})
    await k.save_profile("profile", [])
    await k.upsert_topic(label="t", entity_ids=[], seen_at=day(0))
    await k.bump_disclosure(2)
    await env.db.save_memory("lyra", sid, "rolling summary")
    await env.db.save_memory_artifact(session_id=sid, artifact_type="fact", content="legacy artifact")
    await env.db.record_event(sid, "x")
    await env.db.db.execute("INSERT INTO observations (session_id, at, kind, text) VALUES (?, 'a', 'scene', 't')", (sid,))
    await env.db.db.execute("INSERT INTO perception_minutes (minute) VALUES ('m')")
    await env.db.db.execute("INSERT INTO initiative_ledger (attention_key, delivered_at) VALUES ('k', 'a')")
    await env.db.db.execute("INSERT INTO memory_jobs (kind, created_at, updated_at) VALUES ('embed', 'a', 'a')")
    await env.db.db.commit()


DERIVED = ["facts", "entities", "edges", "episodes", "person_profile", "insights", "routines", "style_profile",
           "open_loops", "topics", "relationship_state", "lyra_self", "memory_jobs", "memory_artifacts", "memories"]
CONVERSATION = ["turn_signals", "observations", "audio_clips", "perception_minutes", "initiative_ledger",
                "conversation_events", "messages", "sessions", "memory_items", "memory_vectors"]


async def test_forget_all_keeps_conversations_by_default(env, admin):
    await _populate_everything(env, admin)
    await admin.forget_all()
    for table in DERIVED:
        assert await rows(env, f"SELECT 1 FROM {table}") == [], table
    assert len(await rows(env, "SELECT 1 FROM messages")) == 6 and len(await rows(env, "SELECT 1 FROM sessions")) == 1
    assert len(await rows(env, "SELECT 1 FROM turn_signals")) == 2 and len(await rows(env, "SELECT 1 FROM audio_clips")) == 2
    assert {r["kind"] for r in await rows(env, "SELECT kind FROM memory_items")} == {"turn"}  # still searchable
    assert [r["op"] for r in await rows(env, "SELECT op FROM graph_outbox")] == ["wipe"]  # Neo4j is wiped too
    assert list(admin.audio.root.rglob("*.opus"))  # audio kept
    assert (await rows(env, "SELECT MAX(version) AS v FROM schema_version"))[0]["v"] == 3


async def test_forget_all_with_conversations_empties_everything_but_the_schema_version(env, admin):
    await _populate_everything(env, admin)
    await admin.forget_all(include_conversations=True)
    for table in DERIVED + CONVERSATION:
        assert await rows(env, f"SELECT 1 FROM {table}") == [], table
    assert await rows(env, "SELECT rowid FROM fts_memory WHERE fts_memory MATCH '\"Acme\"'") == []
    assert not admin.audio.root.exists()
    assert [r["version"] for r in await rows(env, "SELECT version FROM schema_version")] == [1, 2, 3]
    sid = await env.db.create_session()  # the store still works afterwards
    await env.db.add_message(sid, "user", "fresh start")
    assert len(await env.db.get_messages(sid)) == 1


async def test_forget_all_without_an_audio_archive(env):
    await MemoryAdmin(env.db, env.knowledge).forget_all(include_conversations=True)
