"""Tests for backend/core/initiative.py."""

from datetime import UTC, datetime, timedelta

from backend.core.initiative import (
    InMemoryInitiativeLedger,
    InitiativeEngine,
    InitiativeSlot,
    InitiativeState,
    OpenLoopItem,
    ReviewerDecision,
    build_followup_slots,
    build_late_night_slot,
    build_social_time_nudge_slot,
    build_weekly_slot,
)


class FakeClock:
    def __init__(self, start_s: float = 1000.0) -> None:
        self.now_s = start_s

    def __call__(self) -> float:
        return self.now_s

    def advance(self, seconds: float) -> None:
        self.now_s += seconds


class FakeReviewer:
    def __init__(self, decision: ReviewerDecision | dict | None = None) -> None:
        self.decision = decision or ReviewerDecision(action="null")
        self.calls: int = 0

    async def review(self, slots, *, context=None):
        self.calls += 1
        return self.decision


def _slot(slot_id: str = "s1", key: str = "k1", rev: int = 1, exempt: bool = False) -> InitiativeSlot:
    return InitiativeSlot(
        slot_id=slot_id,
        mind="test",
        attention_key=key,
        revision=rev,
        summary="Check in",
        cooldown_exempt=exempt,
    )


async def test_never_fires_during_speech_or_within_2s():
    clock = FakeClock(100.0)
    reviewer = FakeReviewer({"action": "prompt", "instruction": "Say hi", "slot_ids": ["s1"], "reason": "ok"})
    engine = InitiativeEngine(reviewer, InMemoryInitiativeLedger(), clock=clock)

    # User currently speaking
    res = await engine.tick([_slot()], InitiativeState(user_speaking=True))
    assert not res.fired and res.skipped_reason == "user_speaking"

    # 1.5s after speech ended -> blocked
    res = await engine.tick([_slot()], InitiativeState(last_speech_end_s=98.5))
    assert not res.fired and res.skipped_reason == "speech_guard"

    # 2.0s after speech ended -> allowed
    clock.advance(0.5)
    res = await engine.tick([_slot()], InitiativeState(last_speech_end_s=98.5))
    assert res.fired
    assert reviewer.calls == 1


async def test_cooldown_15_min_and_arrival_exempt_once():
    clock = FakeClock(1000.0)
    reviewer = FakeReviewer(ReviewerDecision(action="prompt", instruction="Hey!", slot_ids=["s1"], reason="ok"))
    ledger = InMemoryInitiativeLedger()
    engine = InitiativeEngine(reviewer, ledger, clock=clock)

    # First prompt fires
    res1 = await engine.tick([_slot("s1", "k1", 1)], InitiativeState())
    assert res1.fired

    # 5 min later, regular slot is blocked by 15-min cooldown
    clock.advance(300.0)
    res2 = await engine.tick([_slot("s2", "k2", 1)], InitiativeState())
    assert not res2.fired and res2.skipped_reason == "cooldown"

    # Arrival slot is exempt from cooldown once
    reviewer.decision = ReviewerDecision(action="prompt", instruction="Welcome back!", slot_ids=["arr"], reason="arrival")
    res_arr = await engine.tick([_slot("arr", "arrival:1", 1, exempt=True)], InitiativeState())
    assert res_arr.fired

    # Same arrival slot cannot repeat (ledger blocks it)
    res_arr2 = await engine.tick([_slot("arr", "arrival:1", 1, exempt=True)], InitiativeState())
    assert not res_arr2.fired and res_arr2.skipped_reason == "no_fresh_slots"

    # After 15 min from last prompt, regular slot fires
    clock.advance(900.0)
    reviewer.decision = ReviewerDecision(action="prompt", instruction="How was it?", slot_ids=["s2"], reason="ok")
    res3 = await engine.tick([_slot("s2", "k2", 1)], InitiativeState())
    assert res3.fired


async def test_quiet_mode_not_listening_and_backoff():
    clock = FakeClock(100.0)
    reviewer = FakeReviewer(ReviewerDecision(action="null"))
    engine = InitiativeEngine(reviewer, InMemoryInitiativeLedger(), clock=clock)

    assert (await engine.tick([_slot()], InitiativeState(pipeline_state="speaking"))).skipped_reason == "not_listening"
    assert (await engine.tick([_slot()], InitiativeState(quiet_until_s=200.0))).skipped_reason == "quiet_mode"

    # Null decision triggers 40 -> 80 -> 120s backoff
    assert (await engine.tick([_slot()], InitiativeState())).skipped_reason == "reviewer_null"
    clock.advance(39.0)
    assert (await engine.tick([_slot()], InitiativeState())).skipped_reason == "backoff"
    clock.advance(1.0)
    assert (await engine.tick([_slot()], InitiativeState())).skipped_reason == "reviewer_null"
    clock.advance(79.0)
    assert (await engine.tick([_slot()], InitiativeState())).skipped_reason == "backoff"


def test_followup_weekly_and_healthy_companion_minds():
    now = datetime(2026, 12, 6, 20, 0, tzinfo=UTC)  # Sunday 20:00
    loops = [
        OpenLoopItem(id=1, text="OS exam", kind="exam" if False else "event", due_at=now + timedelta(hours=12), followups=0),
        OpenLoopItem(id=2, text="Already asked today", due_at=now, followups=1, last_followup_at=now - timedelta(hours=2)),
        OpenLoopItem(id=3, text="Maxed out", due_at=now, followups=2),
    ]
    slots, to_drop = build_followup_slots(loops, now=now, max_followups=2)
    assert len(slots) == 1 and slots[0].metadata["loop_id"] == 1
    assert to_drop == [3]

    weekly = build_weekly_slot(now=now, weekly_summary="Good week", week_key="2026-W49")
    assert weekly is not None and weekly.importance == "regular"

    late = build_late_night_slot(local_now=datetime(2026, 12, 6, 1, 45), familiarity=2)
    assert late is not None
    assert build_late_night_slot(local_now=datetime(2026, 12, 6, 1, 45), familiarity=1) is None

    social = build_social_time_nudge_slot(
        now=now,
        talk_increase_pct=60.0,
        consecutive_weeks=3,
        people_mentions_down=True,
        last_nudge_at=now - timedelta(days=31),
    )
    assert social is not None
    assert (
        build_social_time_nudge_slot(
            now=now,
            talk_increase_pct=60.0,
            consecutive_weeks=3,
            people_mentions_down=True,
            last_nudge_at=now - timedelta(days=10),
        )
        is None
    )
