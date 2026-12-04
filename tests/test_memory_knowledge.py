"""KnowledgeStore mutations not covered elsewhere: dedupe, updates, no-ops."""

import asyncio
import json
from datetime import datetime, timezone

import pytest

from backend.memory.search import Hit, _age_days, format_hit
from tests.test_memory_fakes import Env, FakeLLM, day, make_services


@pytest.fixture
def env(db) -> Env:
    return Env(db)


async def test_open_loops_dedupe_and_follow_the_lifecycle(env):
    k = env.knowledge
    first = await k.add_open_loop(text="exam", kind="event", due_at=None, entity_ids=[], source_turn_id="t1")
    assert await k.add_open_loop(text="exam", kind="event", due_at=None, entity_ids=[], source_turn_id="t2") == first
    assert await k.set_loop_status(first, "followed_up")
    assert await k.set_loop_status(first, "closed")
    assert not await k.set_loop_status(first, "dropped")  # closed loops stay closed
    assert not await k.set_loop_status(999, "closed")
    again = await k.add_open_loop(text="exam", kind="event", due_at=None, entity_ids=[], source_turn_id="t3")
    assert again != first  # a closed loop does not block a new one with the same text


async def test_lyra_self_is_deduped(env):
    k = env.knowledge
    a = await k.add_lyra_self(statement="I like rain", topic=None, said_at=day(0), turn_id="t1")
    assert await k.add_lyra_self(statement="I like rain", topic="x", said_at=day(1), turn_id="t2") == a
    assert len(await env.rows("SELECT 1 FROM lyra_self")) == 1


async def test_routines_update_in_place_and_merge_evidence(env):
    k = env.knowledge
    a = await k.upsert_routine(name="Late coding", schedule={"from": "21:00"}, evidence=["t1"], confidence=0.5)
    b = await k.upsert_routine(name="late coding", schedule={"from": "22:00"}, evidence=["t2"], confidence=0.8)
    assert a == b
    [row] = await env.rows("SELECT * FROM routines")
    assert json.loads(row["schedule_json"]) == {"from": "22:00"} and json.loads(row["evidence_json"]) == ["t1", "t2"]
    assert row["confidence"] == 0.8


async def test_style_is_versioned_only_on_change(env):
    k = env.knowledge
    assert await k.latest_style() is None
    assert await k.save_style({"humour": "dry"}) == 1
    assert await k.save_style({"humour": "dry"}) is None
    assert await k.save_style({"humour": "playful"}) == 2
    assert (await k.latest_style())["humour"] == "playful"


async def test_topics_accumulate(env):
    k = env.knowledge
    a = await k.upsert_topic(label="Placements", entity_ids=[], seen_at=day(0), turns=3)
    assert await k.upsert_topic(label="placements", entity_ids=[1], seen_at=day(2), turns=2) == a
    [row] = await env.rows("SELECT * FROM topics")
    assert (row["turn_count"], row["first_seen"], row["last_seen"], row["entity_ids_json"]) == (5, day(0), day(2), "[1]")


async def test_disclosure_is_an_ema(env):
    k = env.knowledge
    await k.bump_disclosure(3)
    await k.bump_disclosure(0)
    assert (await env.rows("SELECT disclosure_depth FROM relationship_state"))[0]["disclosure_depth"] == pytest.approx(2.7)


async def test_insight_merge_never_lowers_confidence_and_bumps_version(env):
    k = env.knowledge
    a = await k.upsert_insight(kind="pattern", text="Codes late", evidence=["a", "b"], confidence=0.9)
    assert await k.upsert_insight(kind="pattern", text="codes   late!", evidence=["b", "c"], confidence=0.4) == a
    [row] = await env.rows("SELECT * FROM insights")
    assert (row["version"], row["confidence"], json.loads(row["evidence_json"])) == (2, 0.9, ["a", "b", "c"])


def test_dates_degrade_gracefully():
    assert _age_days(None, datetime.now(timezone.utc)) == 0.0
    assert _age_days("garbage", datetime.now(timezone.utc)) == 0.0
    assert _age_days("2026-12-01T00:00:00", datetime(2026, 12, 3, tzinfo=timezone.utc)) == pytest.approx(2.0)  # naive = UTC
    line = format_hit(Hit(item_id=1, kind="turn", ref_id=1, text="hello", occurred_at="garbage", role="assistant"))
    assert line == 'earlier I said: "hello"'
    long = format_hit(Hit(item_id=1, kind="turn", ref_id=1, text="x" * 300, occurred_at="2026-12-01T00:00:00", role="user"))
    assert long.endswith('..."') and len(long) < 200


async def test_the_worker_loop_survives_a_failing_tick(env, tmp_path):
    svc = await make_services(env.db, tmp_path, FakeLLM())
    calls = []

    async def broken() -> list[int]:
        calls.append(1)
        raise RuntimeError("tick failed")

    svc.worker.schedule = broken
    svc.worker.poll_s = 0.01
    svc.start()
    for _ in range(100):
        await asyncio.sleep(0.01)
        if len(calls) >= 2:
            break
    assert svc.health == {"memory": "ok", "archive_audio": "off", "memory_worker": "ok"}
    await svc.stop()
    assert len(calls) >= 2 and svc.health["memory_worker"] == "stopped"


async def test_a_session_end_extraction_waits_for_nothing_but_a_normal_one_waits_for_idle(env, tmp_path):
    svc = await make_services(env.db, tmp_path, FakeLLM({}))
    svc.settings.MEMORY_IDLE_S = 1000
    sid = await env.session()
    await env.turn(sid, "t1", "hi")
    await svc.worker.enqueue("extract", {"session_id": sid, "trigger": "idle"})
    assert await svc.worker.run_once() == 0  # not idle: stays queued
    assert (await env.rows("SELECT status FROM memory_jobs"))[0]["status"] == "pending"
