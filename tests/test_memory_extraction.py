"""Extraction (E19) and the supersede / confirm / negate rules (plan 11.3)."""

import pytest
from pydantic import ValidationError

from backend.memory.extraction import ExtractionJob
from backend.memory.search import HybridSearch
from tests.test_memory_fakes import FakeLLM, Env, day

TAMIL = "எனக்கு biryani ரொம்ப பிடிக்கும்"


@pytest.fixture
def env(db) -> Env:
    return Env(db)


async def _facts(env, status="active"):
    return await env.knowledge.list_facts(status=status, limit=50)


# ---- KnowledgeStore.apply_fact ----

async def test_new_fact_is_inserted_indexed_and_queued_for_the_graph(env):
    outcome = await env.knowledge.apply_fact(predicate="works_at", object="Acme", evidence=["t1"], canonical_key="works_at:user")
    assert outcome == "inserted"
    [fact] = await _facts(env)
    assert fact["object"] == "Acme" and fact["source_turn_id"] == "t1" and fact["subject_id"] is None
    [item] = await env.rows("SELECT * FROM memory_items WHERE kind = 'fact'")
    assert item["text"] == "works at Acme" and item["ref_id"] == fact["id"]
    assert (await env.rows("SELECT op, entity, row_id FROM graph_outbox"))[-1] == {"op": "upsert", "entity": "fact", "row_id": fact["id"]}


async def test_same_object_again_confirms(env):
    for turn in ("t1", "t2"):
        await env.knowledge.apply_fact(predicate="likes", object="Biryani", evidence=[turn], confidence=0.6, canonical_key="likes:user:biryani")
    outcome = await env.knowledge.apply_fact(predicate="likes", object="biryani", evidence=["t3"], confidence=0.6, canonical_key="likes:user:biryani")
    [fact] = await _facts(env)
    assert outcome == "confirmed" and fact["confirmations"] == 3
    assert fact["confidence"] == pytest.approx(0.8) and fact["evidence_json"] == '["t1", "t2", "t3"]'


async def test_confidence_is_capped_at_one(env):
    for turn in range(8):
        await env.knowledge.apply_fact(predicate="likes", object="tea", evidence=[f"t{turn}"], confidence=0.9, canonical_key="likes:user:tea")
    assert (await _facts(env))[0]["confidence"] == 1.0


async def test_different_object_supersedes_and_keeps_history(env):
    await env.knowledge.apply_fact(predicate="works_at", object="Acme", evidence=["t1"], canonical_key="works_at:user", valid_from=day(0))
    outcome = await env.knowledge.apply_fact(predicate="works_at", object="Beta Labs", evidence=["t2"], canonical_key="works_at:user", valid_from=day(5))
    assert outcome == "superseded"
    active, old = await _facts(env), await _facts(env, "superseded")
    assert [f["object"] for f in active] == ["Beta Labs"]
    assert old[0]["object"] == "Acme" and old[0]["valid_to"] == day(5)


async def test_negation_closes_without_inserting(env):
    await env.knowledge.apply_fact(predicate="likes", object="coffee", evidence=["t1"], canonical_key="likes:user:coffee")
    outcome = await env.knowledge.apply_fact(predicate="likes", object="coffee", evidence=["t2"], canonical_key="likes:user:coffee", negates=True)
    assert outcome == "closed" and await _facts(env) == []
    assert len(await _facts(env, "superseded")) == 1
    assert await env.knowledge.apply_fact(predicate="likes", object="x", evidence=["t3"], canonical_key="likes:user:x", negates=True) == "ignored"


async def test_a_fact_without_evidence_is_refused(env):
    with pytest.raises(ValueError):
        await env.knowledge.apply_fact(predicate="likes", object="tea", evidence=[])


async def test_entity_subject_links_edges_and_aliases(env):
    priya = await env.knowledge.get_or_create_entity("Priya", "person", ["தங்கை"])
    assert await env.knowledge.get_or_create_entity("priya", "person", ["Pri"]) == priya  # case-insensitive match
    assert await env.knowledge.get_or_create_entity("தங்கை", "person") == priya  # alias match
    await env.knowledge.apply_fact(subject="user", predicate="sister_is", object="Priya", evidence=["t1"], canonical_key="sister_is:user")
    await env.knowledge.apply_fact(subject="Priya", predicate="works_as", object="doctor", evidence=["t2"])
    facts = {f["predicate"]: f for f in await _facts(env)}
    assert facts["sister_is"]["object_id"] == priya and facts["works_as"]["subject_id"] == priya
    entity = (await env.rows("SELECT aliases_json FROM entities"))[0]
    assert "Pri" in entity["aliases_json"]


async def test_user_can_edit_and_delete_a_fact(env):
    sid = await env.session()
    await env.knowledge.apply_fact(predicate="works_at", object="Acme", evidence=["t1"], canonical_key="works_at:user", session_id=sid)
    fid = (await _facts(env))[0]["id"]
    edited = await env.knowledge.edit_fact(fid, object="Gamma")
    assert edited["object"] == "Gamma" and edited["confidence"] == 1.0
    assert (await env.rows("SELECT text FROM memory_items WHERE kind = 'fact'"))[0]["text"] == "works at Gamma"
    assert any(e["event_type"] == "memory_fact_edited" for e in await env.db.get_events(sid))
    assert await env.knowledge.edit_fact(999, object="x") is None
    assert await env.knowledge.delete_fact(fid)
    gone = await env.knowledge.get_fact(fid)
    assert gone["status"] == "deleted" and gone["object"] == "" and gone["evidence_json"] == "[]"
    assert await env.rows("SELECT 1 FROM memory_items WHERE kind = 'fact'") == []
    assert (await env.rows("SELECT op FROM graph_outbox ORDER BY id DESC LIMIT 1"))[0]["op"] == "delete"
    assert not await env.knowledge.delete_fact(999)
    assert not await env.knowledge.delete_fact(fid)  # already deleted
    assert await env.knowledge.edit_fact(fid, object="back") is None  # deleted facts stay deleted


async def test_list_and_search_facts(env):
    await env.knowledge.apply_fact(predicate="likes", object="biryani", evidence=["t1"], canonical_key="a")
    await env.knowledge.apply_fact(predicate="works_at", object="Acme", evidence=["t1"], canonical_key="b")
    assert [f["object"] for f in await env.knowledge.list_facts(q="biry")] == ["biryani"]
    assert len(await env.knowledge.list_facts(status=None)) == 2
    assert len(await env.knowledge.list_facts(limit=1, offset=1)) == 1


# ---- ExtractionJob ----

FULL = {
    "facts": [
        {"subject": "user", "predicate": "likes", "object": "biryani", "confidence": 0.8, "canonical_key": "likes:user:biryani",
         "source_turn_ids": ["t1"], "lang": "ta"},
        {"subject": "user", "predicate": "sister_is", "object": "Priya", "canonical_key": "sister_is:user", "source_turn_ids": ["t2"]},
        {"subject": "user", "predicate": "has_exam", "object": "Friday", "source_turn_ids": ["nope"]},
    ],
    "entities": [{"name": "Priya", "type": "person", "aliases": ["தங்கை"]}],
    "episode_note": "He talked about food and his sister Priya.",
    "mood": {"label": "calm", "evidence": "words"},
    "importance": [{"turn_id": "t1", "score": 3}, {"turn_id": "t2", "score": 7}, {"turn_id": "ghost", "score": 9}],
    "open_loops": [{"text": "exam on Friday", "kind": "event", "due_at": "2026-12-05", "entities": ["Priya"], "source_turn_id": "t2"}],
    "lyra_self": [{"statement": "I said my favourite song is Kolaveri", "topic": "music", "turn_id": "t1"},
                  {"statement": "bogus", "turn_id": "t2x"}],
    "boundaries": [{"text": "don't talk about my weight", "scope": "topic", "source_turn_id": "t2"}],
    "disclosure_depth": 2,
}


async def _window(env):
    sid = await env.session()
    await env.turn(sid, "t1", TAMIL, "Nice, I love it too.", at=0, lang="ta")
    await env.turn(sid, "t2", "My sister Priya has an exam on Friday. Don't talk about my weight.", "Okay.", at=0.1, lang="en")
    return sid


async def test_extraction_writes_every_layer_with_evidence(env):
    sid = await _window(env)
    llm = FakeLLM(FULL)
    result = await ExtractionJob(env.db, env.knowledge, llm).run(sid, 0)

    assert result["upto_id"] == 4
    facts = {f["predicate"]: f for f in await _facts(env)}
    assert set(facts) == {"likes", "sister_is", "boundary"}  # the fact citing an unknown turn was dropped
    assert facts["likes"]["lang"] == "ta" and facts["likes"]["source_turn_id"] == "t1"
    assert facts["likes"]["valid_from"] == day(0)  # the evidence turn's time
    assert facts["boundary"]["object"] == "don't talk about my weight" and facts["boundary"]["confidence"] == 1.0
    assert result["stats"]["facts_dropped_no_evidence"] == 1
    assert [e["name"] for e in await env.rows("SELECT name FROM entities")] == ["Priya"]
    [episode] = await env.rows("SELECT * FROM episodes")
    assert episode["summary"].startswith("He talked") and episode["mood"] == "calm" and episode["lang"] in ("ta", "en")
    assert episode["evidence_json"] == '["t1", "t2"]'
    imp = {r["turn_id"]: r["importance"] for r in await env.rows("SELECT turn_id, importance FROM messages WHERE role = 'user'")}
    assert imp == {"t1": 3, "t2": 7}
    [loop] = await env.rows("SELECT * FROM open_loops")
    assert loop["text"] == "exam on Friday" and loop["source_turn_id"] == "t2" and loop["status"] == "open"
    [self_row] = await env.rows("SELECT * FROM lyra_self")
    assert self_row["turn_id"] == "t1" and self_row["statement"].startswith("I said")
    [rel] = await env.rows("SELECT disclosure_depth FROM relationship_state")
    assert rel["disclosure_depth"] == 2.0
    # everything derived is searchable
    assert {r["kind"] for r in await env.rows("SELECT kind FROM memory_items WHERE kind != 'turn'")} == {"fact", "episode"}


async def test_the_prompt_carries_the_window_known_facts_and_open_loops(env):
    sid = await _window(env)
    await env.knowledge.apply_fact(predicate="works_at", object="Acme", evidence=["old"], canonical_key="works_at:user")
    await env.knowledge.add_open_loop(text="old loop", kind="plan", due_at=None, entity_ids=[], source_turn_id="old")
    llm = FakeLLM({})
    await ExtractionJob(env.db, env.knowledge, llm).run(sid, 0)
    payload = llm.payload()
    assert [t["turn_id"] for t in payload["turns"]] == ["t1", "t1", "t2", "t2"]
    assert payload["turns"][0]["text"] == TAMIL
    assert payload["known_facts"] == [{"canonical_key": "works_at:user", "predicate": "works_at", "object": "Acme"}]
    assert payload["open_loops_known"][0]["text"] == "old loop"
    assert llm.calls[0]["purpose"] == "memory_extract" and "facts" in llm.calls[0]["schema"]["properties"]


async def test_only_new_turns_are_sent_and_deleted_or_unavailable_ones_are_not(env):
    sid = await env.session()
    await env.turn(sid, "t1", "first")
    await env.turn(sid, "t2", "[voice message, transcript unavailable]")
    await env.turn(sid, "t3", "secret")
    await env.turn(sid, "t4", "kept")
    await env.db.db.execute("UPDATE messages SET deleted_at = 'x' WHERE turn_id = 't3'")
    await env.db.db.commit()
    llm = FakeLLM({})
    result = await ExtractionJob(env.db, env.knowledge, llm).run(sid, 1)
    assert [t["turn_id"] for t in llm.payload()["turns"]] == ["t4"]
    assert result["upto_id"] == 4


async def test_no_user_turns_means_no_llm_call(env):
    sid = await env.session()
    await env.turn(sid, "t1", "[voice message, transcript unavailable]")
    llm = FakeLLM()
    assert (await ExtractionJob(env.db, env.knowledge, llm).run(sid, 0))["skipped"] == "no user turns"
    assert llm.calls == []
    assert await ExtractionJob(env.db, env.knowledge, llm).run(sid, 99) == {"upto_id": 99}


async def test_single_user_turn_is_the_fallback_evidence(env):
    sid = await env.session()
    await env.turn(sid, "t1", "I work at Acme")
    llm = FakeLLM({"facts": [{"predicate": "works_at", "object": "Acme", "canonical_key": "works_at:user"}]})
    await ExtractionJob(env.db, env.knowledge, llm).run(sid, 0)
    assert (await _facts(env))[0]["source_turn_id"] == "t1"


async def test_no_evidence_with_several_user_turns_is_dropped(env):
    sid = await env.session()
    await env.turn(sid, "t1", "a")
    await env.turn(sid, "t2", "b")
    llm = FakeLLM({"facts": [{"predicate": "works_at", "object": "Acme"}], "boundaries": [{"text": "x"}]})
    result = await ExtractionJob(env.db, env.knowledge, llm).run(sid, 0)
    assert await _facts(env) == [] and result["stats"]["boundaries_dropped_no_evidence"] == 1


async def test_tamil_fact_is_found_by_a_tamil_and_a_cross_lingual_query(env):
    sid = await env.session()
    await env.turn(sid, "t1", TAMIL, lang="ta")
    llm = FakeLLM({"facts": [{"predicate": "likes", "object": "பிரியாணி", "source_turn_ids": ["t1"], "lang": "ta"}]})
    await ExtractionJob(env.db, env.knowledge, llm).run(sid, 0)
    await env.index.embed_pending()
    search = HybridSearch(env.db, env.embedder, env.vectors)
    ta, _ = await search.hybrid("பிரியாணி பிடிக்குமா", use_graph=False)
    en, _ = await search.hybrid("biryani", use_graph=False)
    assert "பிரியாணி" in ta[0].text and ta[0].kind == "fact"
    assert any(h.kind == "fact" for h in en)


async def test_closing_a_known_loop(env):
    sid = await env.session()
    await env.turn(sid, "t1", "the exam went well")
    loop = await env.knowledge.add_open_loop(text="exam on Friday", kind="event", due_at=None, entity_ids=[], source_turn_id="t0")
    llm = FakeLLM({"closed_loops": [{"open_loop_id": loop, "resolution": "went well"}, {"open_loop_id": 999}]})
    result = await ExtractionJob(env.db, env.knowledge, llm).run(sid, 0)
    assert (await env.rows("SELECT status FROM open_loops"))[0]["status"] == "closed" and result["stats"]["loops_closed"] == 1


async def test_a_failure_midway_leaves_nothing_behind(env, monkeypatch):
    sid = await _window(env)

    async def boom(**_):
        raise RuntimeError("disk")

    monkeypatch.setattr(env.knowledge, "add_episode", boom)
    with pytest.raises(RuntimeError):
        await ExtractionJob(env.db, env.knowledge, FakeLLM(FULL)).run(sid, 0)
    for table in ("facts", "entities", "open_loops", "lyra_self", "graph_outbox"):
        assert await env.rows(f"SELECT 1 FROM {table}") == [], table
    assert await env.rows("SELECT 1 FROM memory_items WHERE kind != 'turn'") == []
    assert await env.rows("SELECT 1 FROM messages WHERE importance IS NOT NULL") == []


async def test_one_repair_retry_then_failure(env):
    sid = await env.session()
    await env.turn(sid, "t1", "I work at Acme")
    llm = FakeLLM({"facts": "not a list"}, {"facts": [{"predicate": "works_at", "object": "Acme", "source_turn_ids": ["t1"]}]})
    await ExtractionJob(env.db, env.knowledge, llm).run(sid, 0)
    assert [c["purpose"] for c in llm.calls] == ["memory_extract", "memory_extract_repair"]
    assert "not valid" in llm.calls[1]["messages"][-1]["content"] and len(await _facts(env)) == 1
    twice = FakeLLM({"facts": 1}, {"facts": 2})
    with pytest.raises(ValidationError):
        await ExtractionJob(env.db, env.knowledge, twice).run(sid, 0)
    assert len(twice.calls) == 2
    raising = FakeLLM(ValueError("bad json"), {})
    await ExtractionJob(env.db, env.knowledge, raising).run(sid, 0)  # an unparseable reply also gets one repair
    assert len(raising.calls) == 2
