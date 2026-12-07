from datetime import datetime, timezone

from backend.core.companion import BrainReviewer, Companion
from backend.core.initiative import OpenLoopItem
from tests.fakes_brain import FakeBrain


def _c(now, **kw):
    t = [0.0]
    return Companion(clock=lambda: t[0], now_fn=lambda: now, **kw), t


async def test_now_block_has_header_mood_and_memory_and_fits_budget():
    c, _ = _c(datetime(2026, 12, 4, 23, 40, tzinfo=timezone.utc))
    await c.on_user_turn("I am so tired of this job", lang="en", voice_label="sad")
    block = await c.now_block(lang="en", memory_lines=["exam on Friday", "likes filter coffee"])
    assert block.startswith('<now time="Fri 23:40" lang="en"') and block.endswith("</now>")
    assert "memory: exam on Friday" in block and "lyra_mood" in block and "style_hint" in block
    assert "voice: sad" in block
    big = await c.now_block(lang="en", memory_lines=["x" * 300] * 20)
    assert len(big) <= 1400


async def test_camera_off_hides_perception_lines():
    c, _ = _c(datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc))
    block = await c.now_block(lang="en")
    assert 'camera="off"' in block and "face:" not in block


async def test_user_sadness_lowers_lyra_pleasure():
    c, _ = _c(datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc))
    before = c.mood.p
    await c.on_user_turn("rough day", lang="en", voice_label="sad")
    assert c.mood.p < before


async def test_initiative_stays_quiet_when_reviewer_says_null():
    brain = FakeBrain(json_result={"action": "null"})
    c, t = _c(datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc), reviewer=BrainReviewer(brain))
    loop = OpenLoopItem(id=1, text="exam on Friday", kind="event", due_at=datetime(2026, 12, 4, 20, 0, tzinfo=timezone.utc))
    t[0] = 100.0
    instr, _ = await c.initiative_tick(pipeline_state="listening", open_loops=[loop])
    assert instr is None


async def test_initiative_fires_once_then_ledger_blocks_repeats():
    brain = FakeBrain(
        json_result={"action": "prompt", "instruction": "Ask how the exam prep is going.", "slot_ids": ["followup:1:1"]}
    )
    c, t = _c(datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc), reviewer=BrainReviewer(brain))
    loop = OpenLoopItem(id=1, text="exam on Friday", kind="event", due_at=datetime(2026, 12, 4, 20, 0, tzinfo=timezone.utc))
    t[0] = 100.0
    instr, _ = await c.initiative_tick(pipeline_state="listening", open_loops=[loop])
    assert instr == "Ask how the exam prep is going."
    t[0] = 5000.0
    again, _ = await c.initiative_tick(pipeline_state="listening", open_loops=[loop])
    assert again is None  # same attention_key + revision is never repeated


async def test_never_fires_while_user_is_speaking_or_busy():
    brain = FakeBrain(json_result={"action": "prompt", "instruction": "x", "slot_ids": []})
    c, t = _c(datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc), reviewer=BrainReviewer(brain))
    loop = OpenLoopItem(id=2, text="call mom", kind="plan", due_at=datetime(2026, 12, 4, 13, 0, tzinfo=timezone.utc))
    t[0] = 100.0
    c.user_speaking = True
    assert (await c.initiative_tick(pipeline_state="listening", open_loops=[loop]))[0] is None
    c.user_speaking = False
    assert (await c.initiative_tick(pipeline_state="speaking", open_loops=[loop]))[0] is None
    assert brain.calls == []


async def test_db_relationship_store_roundtrip(db):
    from backend.core.companion import DbRelationshipStore
    from backend.core.relationship import RelationshipState

    store = DbRelationshipStore(db)
    assert (await store.load()).sessions == 0
    await store.save(RelationshipState(sessions=3, days_known=9, familiarity=2, nickname="Lebi"))
    got = await store.load()
    assert (got.sessions, got.days_known, got.familiarity, got.nickname) == (3, 9, 2, "Lebi")
