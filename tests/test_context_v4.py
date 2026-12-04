from datetime import datetime, timezone
from types import SimpleNamespace

from backend.core.companion import Companion
from backend.core.context_v4 import V4ContextAssembler


class FakeSearch:
    async def retrieve_for_prompt(self, query, **kw):
        return SimpleNamespace(lines=["exam on Friday"])


class FakeKnowledge:
    async def latest_profile(self):
        return {"text": "Likes filter coffee."}


async def _asm(db, **kw):
    c = Companion(now_fn=lambda: datetime(2026, 12, 4, 21, 0, tzinfo=timezone.utc))
    memory = SimpleNamespace(search=FakeSearch(), knowledge=FakeKnowledge())
    return V4ContextAssembler(db, c, memory=memory, llm_max_tokens=100, **kw)


async def test_now_block_is_last_and_prefix_is_stable(db):
    sid = await db.create_session("lyra")
    await db.add_message(sid, "user", "hi")
    await db.add_message(sid, "assistant", "hey!")
    await db.add_message(sid, "user", "how's my week?")
    asm = await _asm(db)
    a = await asm.assemble(session_id=sid, persona_id="lyra", system_prompt="You are Lyra.", query="week", budget_tokens=2000)
    assert a[0]["role"] == "system" and "Likes filter coffee." in a[0]["content"]
    assert [m["role"] for m in a] == ["system", "user", "assistant", "user"]
    assert a[-1]["content"].startswith("<now ") and a[-1]["content"].endswith("how's my week?")
    assert "memory: exam on Friday" in a[-1]["content"]

    await db.add_message(sid, "assistant", "busy")
    await db.add_message(sid, "user", "and tomorrow?")
    b = await asm.assemble(session_id=sid, persona_id="lyra", system_prompt="You are Lyra.", query="x", budget_tokens=2000)
    # everything before the final turn only ever grows by appending (cache-stable prefix)
    assert b[: len(a) - 1] == a[:-1]


async def test_history_is_cut_at_whole_turns(db):
    sid = await db.create_session("lyra")
    for i in range(30):
        await db.add_message(sid, "user" if i % 2 == 0 else "assistant", f"message {i} " + "x" * 80)
    await db.add_message(sid, "user", "latest")
    asm = await _asm(db)
    out = await asm.assemble(session_id=sid, persona_id="lyra", system_prompt="S", query="q", budget_tokens=330)
    assert out[-1]["content"].endswith("latest")
    assert 1 < len(out) < 20
    assert all(m["content"].endswith("x" * 80) for m in out[1:-1])
