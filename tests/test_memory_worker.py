"""MemoryWorker: idle gating, queue, dead-letter (E19), brain off, reflection rules (E30)."""

import json
from datetime import datetime, timezone

import pytest

from backend.config import MemorySettings
from backend.memory.graph import GraphProjector
from backend.memory.jobs import MemoryWorker
from tests.test_memory_fakes import Env, FakeLLM, day

FACT = {"facts": [{"predicate": "works_at", "object": "Acme", "canonical_key": "works_at:user", "source_turn_ids": ["t1"]}]}


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0
        self.now = datetime(2026, 12, 5, 2, 0, tzinfo=timezone.utc)  # before REFLECTION_HOUR by default

    def mono(self) -> float:
        return self.t

    def wall(self) -> datetime:
        return self.now


@pytest.fixture
def env(db) -> Env:
    return Env(db)


@pytest.fixture
def clock() -> Clock:
    return Clock()


def make(env, clock, llm, *, brain="api", projector=None, purge=None, **cfg) -> MemoryWorker:
    settings = MemorySettings(MEMORY_JOBS_BRAIN=brain, MEMORY_IDLE_S=20, **cfg)
    return MemoryWorker(env.db, env.knowledge, env.index, llm, projector, settings=settings,
                        clock=clock.wall, monotonic=clock.mono, purge=purge)


async def jobs(env, **where):
    return await env.rows("SELECT kind, status, attempts, last_error, payload_json FROM memory_jobs ORDER BY id")


async def test_nothing_is_queued_until_the_user_is_idle(env, clock):
    sid = await env.session()
    await env.turn(sid, "t1", "I work at Acme")
    worker = make(env, clock, FakeLLM(FACT))
    worker.note_activity()
    clock.t += 5
    await worker.schedule()
    assert "extract" not in [j["kind"] for j in await jobs(env)]
    clock.t += 20
    await worker.schedule()
    assert "extract" in [j["kind"] for j in await jobs(env)]
    assert await worker.run_once() >= 1
    assert [f["object"] for f in await env.knowledge.list_facts()] == ["Acme"]


async def test_session_end_runs_without_waiting_for_idle(env, clock):
    sid = await env.session()
    await env.turn(sid, "t1", "I work at Acme")
    llm = FakeLLM(FACT)
    worker = make(env, clock, llm)
    worker.note_activity()
    await worker.on_session_end(sid)
    await worker.on_session_end(sid)  # deduped
    assert [j["kind"] for j in await jobs(env)] == ["extract", "profile"]
    await worker.run_once()
    assert len(llm.calls) == 1 and len(await env.knowledge.list_facts()) == 1


async def test_extraction_chains_profile_and_embedding(env, clock):
    sid = await env.session()
    await env.turn(sid, "t1", "I work at Acme")
    worker = make(env, clock, FakeLLM(FACT))
    await worker.on_session_end(sid)
    await worker.run_once()
    done = {j["kind"]: j for j in await jobs(env)}
    assert set(done) == {"extract", "profile", "embed"} and all(j["status"] == "done" for j in done.values())
    profile = await env.knowledge.latest_profile()
    assert "works at Acme" in profile["text"]
    assert json.loads(done["embed"]["payload_json"])["embedded"] >= 2  # the turn and the fact


async def test_each_turn_is_extracted_once(env, clock):
    sid = await env.session()
    await env.turn(sid, "t1", "I work at Acme")
    llm = FakeLLM(FACT, {})
    worker = make(env, clock, llm)
    clock.t += 30
    await worker.schedule()
    await worker.run_once()
    await worker.schedule()
    await worker.run_once()
    assert len(llm.calls) == 1  # watermark: nothing new
    await env.turn(sid, "t2", "I also like tea")
    await worker.schedule()
    await worker.run_once()
    assert len(llm.calls) == 2 and [t["turn_id"] for t in llm.payload(1)["turns"]] == ["t2"]


async def test_brain_off_never_calls_the_llm_but_the_archive_and_index_still_work(env, clock):
    sid = await env.session()
    await env.turn(sid, "t1", "I work at Acme", "Nice")
    llm = FakeLLM(FACT)
    worker = make(env, clock, llm, brain="off")
    clock.t += 60
    assert await worker.enqueue("extract", {"session_id": sid}) is None
    assert await worker.enqueue("reflect") is None
    await worker.on_session_end(sid)
    await worker.schedule()
    await worker.run_once()
    assert llm.calls == []
    kinds = [j["kind"] for j in await jobs(env)]
    assert "extract" not in kinds and "reflect" not in kinds and {"profile", "embed"} <= set(kinds)
    assert len(await env.db.get_messages(sid)) == 2  # still archived
    assert await env.knowledge.list_facts() == []


async def test_a_job_row_that_slipped_in_is_still_skipped_when_off(env, clock):
    llm = FakeLLM()
    worker = make(env, clock, llm, brain="off")
    await env.db.db.execute("INSERT INTO memory_jobs (kind, created_at, updated_at) VALUES ('extract', 'x', 'x')")
    await env.db.db.commit()
    assert await worker.run_once() == 0 and llm.calls == []


async def test_no_llm_object_means_no_llm_jobs(env, clock):
    worker = make(env, clock, None)
    assert not worker.brain_enabled and await worker.enqueue("extract", {}) is None


async def test_dead_letter_after_three_attempts_and_the_watermark_stays(env, clock):
    sid = await env.session()
    await env.turn(sid, "t1", "I work at Acme")
    bad = {"facts": "nope"}
    llm = FakeLLM(*[bad] * 6)  # 2 calls (call + repair) per attempt
    worker = make(env, clock, llm)
    await worker.on_session_end(sid)
    await worker.run_once()
    [extract] = [j for j in await jobs(env) if j["kind"] == "extract"]
    assert extract["status"] == "dead" and extract["attempts"] == 3 and "ValidationError" in extract["last_error"]
    assert len(llm.calls) == 6
    assert await env.knowledge.list_facts() == []
    assert [d["kind"] for d in await worker.dead_jobs()] == ["extract"]
    assert await worker.watermark("extract", sid) == 0
    llm.responses.append(FACT)
    await worker.on_session_end(sid)  # a dead job does not block a fresh one
    await worker.run_once()
    assert len(await env.knowledge.list_facts()) == 1


async def test_transient_failure_retries_then_succeeds(env, clock):
    sid = await env.session()
    await env.turn(sid, "t1", "I work at Acme")
    worker = make(env, clock, FakeLLM(ConnectionError("net"), FACT))
    await worker.on_session_end(sid)
    await worker.run_once()
    [extract] = [j for j in await jobs(env) if j["kind"] == "extract"]
    assert extract["status"] == "done" and extract["attempts"] == 2


async def test_running_jobs_are_recovered_after_a_crash(env, clock):
    await env.db.db.execute("INSERT INTO memory_jobs (kind, status, created_at, updated_at) VALUES ('embed', 'running', 'x', 'x')")
    await env.db.db.commit()
    worker = make(env, clock, None)
    await worker.recover()
    assert (await jobs(env))[0]["status"] == "pending"


async def test_graph_sync_and_purge_jobs(env, clock):
    delivered = []

    class Writer:
        async def run(self, cypher, params):
            delivered.append(cypher)

    purged = []

    async def purge() -> int:
        purged.append(1)
        return 1

    worker = make(env, clock, None, projector=GraphProjector(env.db, Writer()), purge=purge)
    await env.knowledge.apply_fact(predicate="likes", object="tea", evidence=["t1"])
    sid = await env.session()
    await env.turn(sid, "t1", "x")
    await env.db.db.execute("UPDATE messages SET deleted_at = 'x'")
    await env.db.db.commit()
    await worker.schedule()
    await worker.run_once()
    assert delivered and purged
    assert await worker.projector.pending() == 0


async def test_background_loop_runs_and_stops(env, clock):
    sid = await env.session()
    await env.turn(sid, "t1", "I work at Acme")
    worker = make(env, clock, FakeLLM(FACT))
    worker.poll_s = 0.01
    await worker.on_session_end(sid)
    worker.start()
    import asyncio

    for _ in range(200):
        await asyncio.sleep(0.01)
        if await env.knowledge.list_facts():
            break
    await worker.stop()
    assert len(await env.knowledge.list_facts()) == 1


# ---- reflection (E30) ----

async def _evidence_turns(env):
    sid = await env.session()
    await env.turn(sid, "d0a", "I coded late again", at=0)
    await env.turn(sid, "d0b", "still coding at midnight", at=0.02)
    await env.turn(sid, "d1a", "coding till 1am again", at=1)
    return sid


def reflection(*insights, **extra):
    return {"insights": list(insights), **extra}


def insight(text, ids, **kw):
    return {"kind": "pattern", "text": text, "evidence_turn_ids": ids, "confidence": 0.7, **kw}


async def run_reflection(env, clock, llm):
    worker = make(env, clock, llm)
    clock.t += 60
    await worker.enqueue("reflect", {"trigger": "nightly"}, dedupe_key="reflect")
    await worker.run_once()
    return worker


async def test_reflection_keeps_only_well_evidenced_non_sensitive_insights(env, clock):
    await _evidence_turns(env)
    llm = FakeLLM(reflection(
        insight("Codes late at night", ["d0a", "d1a"]),                       # 2 turns, 2 days: kept
        insight("Works hard", ["d0a"]),                                        # 1 turn
        insight("Codes in bursts", ["d0a", "d0b"]),                            # 2 turns, 1 day
        insight("Seems to be depressed", ["d0a", "d1a"]),                      # keyword
        insight("Likes quiet evenings", ["d0a", "d1a"], sensitive_category="religion"),  # category
        insight("அரசியல் பேசுவதில்லை", ["d0a", "d1a"]),                         # Tamil keyword
        insight("Ghost evidence", ["nope1", "nope2"]),                          # unknown turns
    ))
    await run_reflection(env, clock, llm)
    insights = await env.rows("SELECT text, evidence_json, status FROM insights")
    assert [i["text"] for i in insights] == ["Codes late at night"]
    assert json.loads(insights[0]["evidence_json"]) == ["d0a", "d1a"]
    assert (await env.rows("SELECT kind FROM memory_items WHERE kind = 'insight'"))


async def test_reflection_writes_routines_style_topics_and_profile_hints(env, clock):
    await _evidence_turns(env)
    llm = FakeLLM(reflection(
        routines=[{"name": "late-night coding", "schedule": {"days": [1, 2], "from": "21:00", "to": "00:30"}, "confidence": 0.8,
                   "evidence_turn_ids": ["d0a", "d1a"]}],
        style={"tanglish_ratio": 0.4, "humour": "dry", "slang": ["machan"], "prefers_reply_length": "short"},
        topics=[{"label": "placements", "entities": []}],
        profile_hints=["likes short answers"],
    ))
    await run_reflection(env, clock, llm)
    [routine] = await env.rows("SELECT * FROM routines")
    assert json.loads(routine["schedule_json"]) == {"days": [1, 2], "from": "21:00", "to": "00:30"}
    style = await env.knowledge.latest_style()
    assert style["humour"] == "dry" and style["profile_hints"] == ["likes short answers"]
    assert (await env.rows("SELECT label, turn_count FROM topics"))[0]["label"] == "placements"
    profile = await env.knowledge.latest_profile()
    assert "late-night coding 21:00-00:30" in profile["text"] and "Tanglish ratio 0.4" in profile["text"]


async def test_reflection_prompt_contents_and_importance_rule(env, clock):
    sid = await env.session()
    await env.turn(sid, "big", "x" * 200, at=0)
    await env.turn(sid, "small", "y" * 200, at=1)
    await env.knowledge.set_importance({"big": 8, "small": 2})
    await env.knowledge.apply_fact(predicate="likes", object="tea", evidence=["big"], canonical_key="k")
    llm = FakeLLM({})
    await run_reflection(env, clock, llm)
    payload = llm.payload()
    turns = {t["turn_id"]: t for t in payload["turns"]}
    assert len(turns["big"]["text"]) == 200 and len(turns["small"]["text"]) == 80  # importance >= 4 in full
    assert payload["active_facts"] == [{"predicate": "likes", "object": "tea"}]
    assert llm.calls[0]["purpose"] == "memory_reflect"


async def test_same_insight_merges_and_a_dismissed_one_never_returns(env, clock):
    await _evidence_turns(env)
    first = reflection(insight("Codes late at night", ["d0a", "d1a"]))
    second = reflection(insight("codes late at night", ["d0b", "d1a"], confidence=0.9))
    llm = FakeLLM(first, second, second)
    worker = await run_reflection(env, clock, llm)
    await env.turn((await env.rows("SELECT id FROM sessions"))[0]["id"], "d2a", "more", at=2)
    await worker.enqueue("reflect", dedupe_key="reflect2")
    await worker.run_once()
    [row] = await env.rows("SELECT * FROM insights")
    assert row["version"] == 2 and json.loads(row["evidence_json"]) == ["d0a", "d1a", "d0b"] and row["confidence"] == 0.9
    await env.db.db.execute("UPDATE insights SET status = 'dismissed'")
    await env.db.db.commit()
    await env.turn((await env.rows("SELECT id FROM sessions"))[0]["id"], "d3a", "more", at=3)
    await worker.enqueue("reflect", dedupe_key="reflect3")
    await worker.run_once()
    assert [r["status"] for r in await env.rows("SELECT status FROM insights")] == ["dismissed"]


async def test_invalid_reflection_is_dead_lettered_and_old_insights_stay(env, clock):
    await _evidence_turns(env)
    await env.knowledge.upsert_insight(kind="pattern", text="Old insight", evidence=["d0a", "d1a"], confidence=0.6)
    llm = FakeLLM(*[{"insights": "bad"}] * 6)
    worker = await run_reflection(env, clock, llm)
    [job] = [j for j in await jobs(env) if j["kind"] == "reflect"]
    assert job["status"] == "dead" and job["attempts"] == 3
    assert [i["status"] for i in await env.rows("SELECT status FROM insights")] == ["active"]
    assert await worker.watermark("reflect") == 0  # retried the next night
    llm.responses.append(reflection())
    await worker.enqueue("reflect", dedupe_key="reflect")
    await worker.run_once()
    assert [j["status"] for j in await jobs(env) if j["kind"] == "reflect"] == ["dead", "done"]


async def test_reflection_with_no_new_turns_makes_no_call(env, clock):
    llm = FakeLLM()
    await run_reflection(env, clock, llm)
    assert llm.calls == []


async def test_reflection_schedule_nightly_once_and_by_importance(env, clock):
    sid = await _evidence_turns(env)
    llm = FakeLLM(reflection(), reflection())
    worker = make(env, clock, llm, REFLECTION_HOUR=4, REFLECTION_IMPORTANCE_TRIGGER=50)
    clock.t += 60
    await worker.schedule()
    assert "reflect" not in [j["kind"] for j in await jobs(env)]  # before the hour, not enough importance
    await env.knowledge.set_importance({"d0a": 30, "d1a": 25})
    await worker.schedule()
    assert "reflect" in [j["kind"] for j in await jobs(env)]  # importance trigger fires early
    await worker.run_once()
    await env.turn(sid, "d2a", "new day", at=2)
    clock.now = clock.now.replace(hour=5)
    await worker.schedule()
    kinds = [j["kind"] for j in await jobs(env)]
    assert kinds.count("reflect") == 1  # already reflected today: the nightly run waits for tomorrow
    clock.now = clock.now.replace(day=6)
    await worker.schedule()
    assert [j["kind"] for j in await jobs(env)].count("reflect") == 2
