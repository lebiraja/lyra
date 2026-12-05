"""Profile (L4): fixed section order, <= 300 tokens, boundaries never truncated, versioned."""

import json

import pytest

from backend.memory.profile import build_profile
from backend.memory.text import estimate_tokens
from tests.test_memory_fakes import Env


@pytest.fixture
def env(db) -> Env:
    return Env(db)


async def seed(env):
    k = env.knowledge
    await k.apply_fact(predicate="works_at", object="Beta Labs", evidence=["t1"], canonical_key="works_at:user")
    await k.get_or_create_entity("Priya", "person")
    await k.apply_fact(predicate="sister_is", object="Priya", evidence=["t1"], canonical_key="sister_is:user")
    await k.add_open_loop(text="exam on Friday", kind="event", due_at="2026-12-11T00:00:00", entity_ids=[], source_turn_id="t1")
    await k.upsert_routine(name="late-night coding", schedule={"from": "21:00", "to": "00:30"}, evidence=[], confidence=0.8)
    await k.save_style({"tanglish_ratio": 0.5, "prefers_reply_length": "short", "slang": ["machan"]})
    await k.apply_fact(predicate="boundary", object="don't talk about my weight", evidence=["t1"], canonical_key="boundary:weight", confidence=1.0)
    await k.add_lyra_self(statement="my favourite song is Kolaveri", topic="music", said_at="2026-12-01T00:00:00", turn_id="t1")


async def test_sections_come_in_the_fixed_order(env):
    await seed(env)
    await env.db.save_memory("lyra", None, "Talked about the Ooty trip.")
    text, fact_ids = await build_profile(env.db, env.knowledge)
    headers = [line[:-1] for line in text.splitlines() if line.endswith(":")]
    assert headers == ["Who he is", "People", "Right now", "Routines", "How he talks", "Boundaries", "What I've said about myself"]
    assert "- works at Beta Labs" in text and "- sister is Priya" in text
    assert "- exam on Friday (due 2026-12-11)" in text and "- recently: Talked about the Ooty trip." in text
    assert "- late-night coding 21:00-00:30" in text
    assert "- Tanglish ratio 0.5, likes short replies, says machan" in text
    assert "- don't talk about my weight" in text and "- my favourite song is Kolaveri" in text
    assert len(fact_ids) == 3 and estimate_tokens(text) <= 300


async def test_rolling_summaries_feed_the_profile(env):
    await env.db.save_memory("lyra", None, "Summary one.")
    await env.db.save_memory("medusa", None, "Summary two from before the rename.")
    text, _ = await build_profile(env.db, env.knowledge)
    assert "recently: Summary one." in text and "recently: Summary two" in text


async def test_boundaries_are_never_truncated_even_over_budget(env):
    for i in range(30):
        await env.knowledge.apply_fact(predicate="likes", object=f"thing number {i}", evidence=["t"], canonical_key=f"k{i}")
    boundaries = [f"never mention topic number {i} under any circumstances" for i in range(12)]
    for i, b in enumerate(boundaries):
        await env.knowledge.apply_fact(predicate="boundary", object=b, evidence=["t"], canonical_key=f"boundary:{i}", confidence=1.0)
    text, _ = await build_profile(env.db, env.knowledge, max_tokens=60)
    assert all(f"- {b}" in text for b in boundaries)
    assert "Who he is" not in text  # nothing else fits once boundaries use the budget


async def test_the_budget_trims_other_sections_but_keeps_order(env):
    for i in range(60):
        await env.knowledge.apply_fact(predicate="likes", object=f"thing number {i}", evidence=["t"], canonical_key=f"k{i}")
    await env.knowledge.apply_fact(predicate="boundary", object="no weight talk", evidence=["t"], canonical_key="boundary:w", confidence=1.0)
    text, ids = await build_profile(env.db, env.knowledge, max_tokens=300)
    assert estimate_tokens(text) <= 300
    assert text.index("Who he is") < text.index("Boundaries") and "- no weight talk" in text
    assert len(ids) <= 9  # at most 8 'who' lines + the boundary


async def test_tamil_costs_more_tokens_per_char(env):
    for i in range(40):
        await env.knowledge.apply_fact(predicate="likes", object=f"பிரியாணி வகை எண் {i} மிகவும் சுவையானது", evidence=["t"], canonical_key=f"k{i}")
    text, _ = await build_profile(env.db, env.knowledge, max_tokens=100)
    assert 0 < estimate_tokens(text) <= 100


async def test_empty_memory_gives_an_empty_profile_and_saves_nothing(env):
    text, ids = await build_profile(env.db, env.knowledge)
    assert (text, ids) == ("", [])


async def test_versioning_is_diff_based_and_capped_at_fifty(env):
    k = env.knowledge
    assert await k.save_profile("v1", [1]) == 1
    assert await k.save_profile("v1", [1]) is None  # unchanged: no new version
    assert await k.save_profile("v2", [2]) == 2
    assert json.loads((await k.latest_profile())["source_fact_ids_json"]) == [2]
    for i in range(3, 60):
        await k.save_profile(f"v{i}", [])
    rows = await env.rows("SELECT MIN(version) AS lo, MAX(version) AS hi, COUNT(*) AS n FROM person_profile")
    assert rows[0] == {"lo": 10, "hi": 59, "n": 50}


async def test_superseded_and_deleted_facts_are_not_in_the_profile(env):
    k = env.knowledge
    await k.apply_fact(predicate="works_at", object="Acme", evidence=["t1"], canonical_key="w")
    await k.apply_fact(predicate="works_at", object="Beta", evidence=["t2"], canonical_key="w")
    await k.apply_fact(predicate="likes", object="secret", evidence=["t3"], canonical_key="s")
    await k.delete_fact((await k.list_facts(q="secret"))[0]["id"])
    text, _ = await build_profile(env.db, k)
    assert "Beta" in text and "Acme" not in text and "secret" not in text
