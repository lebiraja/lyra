"""Initiative engine (GLaDOS pattern): minds, reviewer, ledger, and cooldowns (plan §12)."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, Field

DEFAULT_COOLDOWN_S = 15 * 60.0
SPEECH_GUARD_S = 2.0
BACKOFF_STEPS_S: tuple[float, ...] = (40.0, 80.0, 120.0)


class InitiativeSlot(BaseModel):
    """A candidate unprompted topic published by a mind."""

    slot_id: str
    mind: str
    attention_key: str
    revision: int | str = 1
    importance: Literal["regular", "important"] = "regular"
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    summary: str
    cooldown_exempt: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


class ReviewerDecision(BaseModel):
    """Uniform-object autonomy reviewer output (plan §7.7)."""

    action: Literal["null", "prompt"] = "null"
    instruction: str = ""
    slot_ids: list[str] = Field(default_factory=list)
    reason: str = ""


@runtime_checkable
class Reviewer(Protocol):
    """Brain-backed (or fake) reviewer that decides whether to speak from candidate slots."""

    async def review(
        self,
        slots: list[InitiativeSlot],
        *,
        context: dict[str, Any] | None = None,
    ) -> ReviewerDecision | dict[str, Any]: ...


@runtime_checkable
class InitiativeLedger(Protocol):
    """Tracks delivered (attention_key, revision) pairs so nothing is announced twice."""

    async def has_delivered(self, attention_key: str, revision: int | str) -> bool: ...

    async def record_delivered(
        self,
        attention_key: str,
        revision: int | str,
        *,
        delivered_at: datetime,
        slot_id: str = "",
    ) -> None: ...


class InMemoryInitiativeLedger:
    """In-memory InitiativeLedger for tests and single-session use."""

    def __init__(self) -> None:
        self._entries: dict[tuple[str, str], datetime] = {}

    async def has_delivered(self, attention_key: str, revision: int | str) -> bool:
        return (attention_key, str(revision)) in self._entries

    async def record_delivered(
        self,
        attention_key: str,
        revision: int | str,
        *,
        delivered_at: datetime,
        slot_id: str = "",
    ) -> None:
        self._entries[(attention_key, str(revision))] = delivered_at


class InitiativeState(BaseModel):
    """Runtime snapshot passed to `InitiativeEngine.tick(...)`."""

    pipeline_state: str = "listening"
    user_speaking: bool = False
    last_speech_end_s: float | None = None
    quiet_until_s: float | None = None
    initiative_level: Literal["off", "low", "balanced", "high"] = "balanced"


class InitiativeTickResult(BaseModel):
    """Outcome of a single `InitiativeEngine.tick(...)` evaluation."""

    fired: bool = False
    decision: ReviewerDecision | None = None
    delivered_slots: list[InitiativeSlot] = Field(default_factory=list)
    skipped_reason: str | None = None


class InitiativeEngine:
    """Evaluates mind slots against guards, cooldowns, back-off, reviewer, and ledger."""

    def __init__(
        self,
        reviewer: Reviewer,
        ledger: InitiativeLedger,
        *,
        cooldown_s: float = DEFAULT_COOLDOWN_S,
        speech_guard_s: float = SPEECH_GUARD_S,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._reviewer = reviewer
        self._ledger = ledger
        self._cooldown_s = cooldown_s
        self._speech_guard_s = speech_guard_s
        self._clock = clock
        self._wall_clock = wall_clock or (lambda: datetime.now(UTC))

        self._last_prompt_s: float | None = None
        self._backoff_idx: int = -1
        self._next_allowed_after_backoff_s: float = 0.0

    def reset_backoff(self) -> None:
        """Reset silent back-off (e.g., when user speaks)."""
        self._backoff_idx = -1
        self._next_allowed_after_backoff_s = 0.0

    def _advance_backoff(self, now_s: float) -> None:
        self._backoff_idx = min(self._backoff_idx + 1, len(BACKOFF_STEPS_S) - 1)
        self._next_allowed_after_backoff_s = now_s + BACKOFF_STEPS_S[self._backoff_idx]

    async def tick(
        self,
        slots: Sequence[InitiativeSlot],
        state: InitiativeState,
        *,
        context: dict[str, Any] | None = None,
    ) -> InitiativeTickResult:
        """Run one evaluation tick. Deterministic when `clock` and `wall_clock` are injected."""
        now_s = self._clock()
        now_dt = self._wall_clock()

        if state.initiative_level == "off":
            return InitiativeTickResult(skipped_reason="initiative_off")

        if state.pipeline_state.lower() != "listening":
            return InitiativeTickResult(skipped_reason="not_listening")

        if state.user_speaking:
            self.reset_backoff()
            return InitiativeTickResult(skipped_reason="user_speaking")

        if (
            state.last_speech_end_s is not None
            and (now_s - state.last_speech_end_s) < self._speech_guard_s
        ):
            return InitiativeTickResult(skipped_reason="speech_guard")

        if state.quiet_until_s is not None and now_s < state.quiet_until_s:
            return InitiativeTickResult(skipped_reason="quiet_mode")

        if now_s < self._next_allowed_after_backoff_s:
            return InitiativeTickResult(skipped_reason="backoff")

        # Filter out slots already delivered in ledger
        fresh_slots: list[InitiativeSlot] = []
        for slot in slots:
            if state.initiative_level == "low" and slot.importance != "important":
                continue
            if not await self._ledger.has_delivered(slot.attention_key, slot.revision):
                fresh_slots.append(slot)

        if not fresh_slots:
            return InitiativeTickResult(skipped_reason="no_fresh_slots")

        in_cooldown = (
            self._last_prompt_s is not None and (now_s - self._last_prompt_s) < self._cooldown_s
        )
        if in_cooldown:
            eligible = [s for s in fresh_slots if s.cooldown_exempt]
            if not eligible:
                return InitiativeTickResult(skipped_reason="cooldown")
        else:
            eligible = fresh_slots

        raw_decision = await self._reviewer.review(eligible, context=context)
        decision = (
            raw_decision
            if isinstance(raw_decision, ReviewerDecision)
            else ReviewerDecision.model_validate(raw_decision)
        )

        if decision.action != "prompt" or not decision.instruction.strip():
            self._advance_backoff(now_s)
            return InitiativeTickResult(
                fired=False, decision=decision, skipped_reason="reviewer_null"
            )

        # Record delivered slots in ledger; fallback to first eligible if reviewer omitted slot_ids
        by_id = {s.slot_id: s for s in eligible}
        chosen = [by_id[sid] for sid in decision.slot_ids if sid in by_id] or [eligible[0]]
        for slot in chosen:
            await self._ledger.record_delivered(
                slot.attention_key,
                slot.revision,
                delivered_at=now_dt,
                slot_id=slot.slot_id,
            )

        self._last_prompt_s = now_s
        self.reset_backoff()
        return InitiativeTickResult(fired=True, decision=decision, delivered_slots=chosen)


# ---- Minds ----


class OpenLoopItem(BaseModel):
    """Minimal projection of `open_loops` row needed by FollowUpMind."""

    id: int
    text: str
    kind: Literal["event", "plan", "worry", "question", "promise"] = "event"
    due_at: datetime | None = None
    status: Literal["open", "followed_up", "closed", "dropped"] = "open"
    followups: int = 0
    last_followup_at: datetime | None = None


def build_followup_slots(
    loops: Sequence[OpenLoopItem],
    *,
    now: datetime,
    max_followups: int = 2,
) -> tuple[list[InitiativeSlot], list[int]]:
    """Return (slots, loop_ids_to_drop) for open loops due today/tomorrow or >=2d overdue."""
    slots: list[InitiativeSlot] = []
    to_drop: list[int] = []
    horizon = now + timedelta(days=1)

    for loop in loops:
        if loop.status not in ("open", "followed_up"):
            continue
        if loop.followups >= max_followups:
            to_drop.append(loop.id)
            continue
        if loop.due_at is None or loop.due_at > horizon:
            continue
        if loop.last_followup_at is not None and (now - loop.last_followup_at) < timedelta(days=1):
            continue

        slots.append(
            InitiativeSlot(
                slot_id=f"followup:{loop.id}:{loop.followups + 1}",
                mind="followup",
                attention_key=f"open_loop:{loop.id}",
                revision=loop.followups + 1,
                importance="important",
                confidence=0.9,
                summary=f"Follow up on {loop.kind}: {loop.text}",
                metadata={"loop_id": loop.id, "kind": loop.kind},
            )
        )
    return slots, to_drop


def build_weekly_slot(
    *,
    now: datetime,
    weekly_summary: str | None,
    week_key: str,
) -> InitiativeSlot | None:
    """Publish Sunday-evening weekly insight slot (weekday==6, 18:00-22:59)."""
    if not weekly_summary or now.weekday() != 6 or not (18 <= now.hour <= 22):
        return None
    return InitiativeSlot(
        slot_id=f"weekly:{week_key}",
        mind="weekly",
        attention_key=f"weekly_insight:{week_key}",
        revision=1,
        importance="regular",
        confidence=0.8,
        summary=weekly_summary,
    )


def build_late_night_slot(
    *,
    local_now: datetime,
    familiarity: int,
) -> InitiativeSlot | None:
    """Publish gentle late-night care nudge after 01:30 local time if familiarity >= 2."""
    if familiarity < 2:
        return None
    after_130 = (local_now.hour == 1 and local_now.minute >= 30) or (2 <= local_now.hour < 5)
    if not after_130:
        return None
    night_key = local_now.date().isoformat()
    return InitiativeSlot(
        slot_id=f"late_night:{night_key}",
        mind="healthy_companion",
        attention_key=f"late_night:{night_key}",
        revision=1,
        importance="regular",
        confidence=0.85,
        summary="It is past 01:30; lightly check if he should wrap up and sleep.",
    )


def build_social_time_nudge_slot(
    *,
    now: datetime,
    talk_increase_pct: float,
    consecutive_weeks: int,
    people_mentions_down: bool,
    last_nudge_at: datetime | None = None,
) -> InitiativeSlot | None:
    """Publish 30-day-capped gentle nudge if talk time >= +50% for 3 weeks & people down."""
    if talk_increase_pct < 50.0 or consecutive_weeks < 3 or not people_mentions_down:
        return None
    if last_nudge_at is not None and (now - last_nudge_at) < timedelta(days=30):
        return None
    bucket = now.strftime("%Y-%m")
    return InitiativeSlot(
        slot_id=f"social_nudge:{bucket}",
        mind="healthy_companion",
        attention_key="social_time_nudge",
        revision=bucket,
        importance="regular",
        confidence=0.8,
        summary="Talk time rose >=50% for 3 weeks while people mentions dropped; gently encourage real-world plans.",
    )
