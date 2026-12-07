"""Persona registry + persona-scoped pipeline behavior (greeting, memory)."""

import asyncio


from backend.core.personas import PersonaRegistry
from tests.conftest import FakeLLM


# ---- registry (loads real config/personas/*.yaml) ----


def test_registry_loads_all_personas():
    reg = PersonaRegistry()
    ids = {p["id"] for p in reg.list()}
    assert "lyra" in ids


def test_registry_default_is_lyra():
    reg = PersonaRegistry()
    assert reg.get(None).id == "lyra"
    assert reg.get("nonexistent").id == "lyra"


def test_registry_lyra_listed_first():
    reg = PersonaRegistry()
    assert reg.list()[0]["id"] == "lyra"


def test_lyra_has_memory_and_proactive_flags():
    reg = PersonaRegistry()
    lyra = reg.get("lyra")
    assert lyra.proactive and lyra.cross_session_memory


def test_render_prompt_injects_memory():
    reg = PersonaRegistry()
    lyra = reg.get("lyra")
    rendered = lyra.render_prompt("- They were stressed about a demo.")
    assert "stressed about a demo" in rendered
    assert "{memory}" not in rendered
    # first-time fallback when no memory
    assert "first time" in lyra.render_prompt(None).lower()


# ---- pipeline: persona is locked per session ----


async def test_new_session_adopts_chosen_persona(make_pipeline, db):
    pipeline = make_pipeline()
    sid = await pipeline.set_session(None, "lyra")
    assert pipeline.persona.id == "lyra"
    assert await db.get_session_persona(sid) == "lyra"


async def test_resumed_session_keeps_stored_persona(make_pipeline, db):
    pipeline = make_pipeline()
    sid = await pipeline.set_session(None, "lyra")

    # Resume asking for a different persona — stored one wins.
    other = make_pipeline()
    resumed = await other.set_session(sid, "plain")
    assert resumed == sid
    assert other.persona.id == "lyra"


# ---- Lyra: proactive greeting ----


async def test_lyra_greets_on_fresh_session(make_pipeline, collector):
    pipeline = make_pipeline(llm=FakeLLM(deltas=["Hey, you're back. "]))
    await pipeline.set_session(None, "lyra")
    assert pipeline._turn_task is not None
    await pipeline._turn_task

    greetings = collector.events("assistant_greeting")
    assert greetings, "Lyra should greet proactively"
    assert "".join(g["text"] for g in greetings).startswith("Hey")


# ---- Lyra: cross-session memory ----


async def test_lyra_summarizes_on_shutdown(make_pipeline, db):
    pipeline = make_pipeline(llm=FakeLLM(deltas=["They seem tired but hopeful."]))
    sid = await pipeline.set_session(None, "lyra")
    # skip the greeting task
    if pipeline._turn_task:
        await pipeline._turn_task
    await db.add_message(sid, "user", "work was rough today")
    await db.add_message(sid, "assistant", "that sounds heavy")

    await pipeline.shutdown()

    memories = await db.get_memories("lyra")
    assert memories and "tired but hopeful" in memories[0]


async def test_memory_loaded_into_next_lyra_session(make_pipeline, db):
    await db.save_memory("lyra", "old-session", "They are learning to cook.")
    pipeline = make_pipeline()
    await pipeline.set_session(None, "lyra")
    assert "learning to cook" in pipeline.system_prompt


async def test_no_memory_for_short_conversations(make_pipeline, db):
    pipeline = make_pipeline()
    sid = await pipeline.set_session(None, "lyra")
    if pipeline._turn_task:
        pipeline._turn_task.cancel()
        try:
            await pipeline._turn_task
        except asyncio.CancelledError:
            pass
    # Only the (cancelled) greeting, nothing real said
    await pipeline.shutdown()
    # Greeting may have persisted 0-1 messages; a <2-message convo isn't summarized
    history = await db.get_messages(sid)
    if len(history) < 2:
        assert await db.get_memories("lyra") == []


# ---- D-41 rename: alias + legacy data ----

def test_medusa_alias_resolves_to_lyra():
    reg = PersonaRegistry()
    assert reg.get("medusa").id == "lyra"
    assert reg.exists("medusa")


async def test_legacy_memories_still_load_under_lyra(db):
    await db.save_memory("medusa", "old", "They like chai.")
    await db.save_memory("lyra", "new", "They like coffee.")
    assert await db.get_memories("lyra") == ["They like chai.", "They like coffee."]


def test_adopt_legacy_db_copies_and_keeps_backup(tmp_path):
    import sqlite3
    from backend.db import adopt_legacy_db

    legacy = tmp_path / "medusa.db"
    con = sqlite3.connect(legacy)
    con.execute("CREATE TABLE t (x TEXT)"); con.execute("INSERT INTO t VALUES ('hello')"); con.commit(); con.close()
    target = tmp_path / "lyra.db"
    assert adopt_legacy_db(target) is True
    assert legacy.exists()  # copied, not moved
    assert sqlite3.connect(target).execute("SELECT x FROM t").fetchone() == ("hello",)
    assert adopt_legacy_db(target) is False  # idempotent: never overwrites
