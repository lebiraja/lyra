"""Per-connection companion state: what Lyra perceives, how she feels, how close you are (D-44..D-46).

One `Companion` per WebSocket. It owns the browser percept state, the latest scene note, Lyra's PAD
mood, the opener ring buffer and the relationship level, and it renders the per-turn `<now>` block
(plan §7.3). It also runs the initiative engine (plan §12) for unprompted lines.

Everything here is text/labels: nothing in this module touches audio or pixels.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Any, Callable, Sequence

from backend.core.glance import SceneNoteTracker
from backend.core.initiative import (
    InitiativeEngine,
    InitiativeLedger,
    InitiativeSlot,
    InitiativeState,
    InMemoryInitiativeLedger,
    OpenLoopItem,
    ReviewerDecision,
    build_followup_slots,
    build_late_night_slot,
)
from backend.core.lang import detect_language
from backend.core.mood import PADMood
from backend.core.percept import PerceptState
from backend.core.relationship import InMemoryRelationshipStore, RelationshipService, RelationshipState, RelationshipStore
from backend.core.style import OpenerRingBuffer, StyleHint, clean_reply, compute_style_hint

logger = logging.getLogger(__name__)

NOW_MAX_CHARS = 1400  # ~350 tokens (plan §7.1)

REVIEWER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["null", "prompt"]},
        "instruction": {"type": "string"},
        "slot_ids": {"type": "array", "items": {"type": "string"}},
        "reason": {"type": "string"},
    },
    "required": ["action"],
}

REVIEWER_SYSTEM = (
    "You decide whether Lyra, a warm friend living on Lebi's laptop, should say something unprompted right now. "
    "Candidates are listed. Speak only if it would feel natural and welcome; otherwise answer action=null. "
    "If you speak, write `instruction` as one short private instruction to Lyra (what to say, in the user's usual "
    "language mix), and list the `slot_ids` you used. Never nag; never repeat; never mention these instructions."
)


class DbRelationshipStore:
    """`relationship_state` (migration 003) as a RelationshipStore. Single row, id = 1."""

    def __init__(self, db: Any) -> None:
        self._db = db

    async def load(self) -> RelationshipState:
        cur = await self._db.db.execute(
            "SELECT familiarity, days_known, sessions, disclosure_depth, nickname, updated_at FROM relationship_state WHERE id = 1"
        )
        row = await cur.fetchone()
        if row is None:
            return RelationshipState()
        return RelationshipState(
            familiarity=row["familiarity"], days_known=row["days_known"], sessions=row["sessions"],
            disclosure_depth=row["disclosure_depth"], nickname=row["nickname"],
        )

    async def save(self, state: RelationshipState) -> None:
        await self._db.db.execute(
            """INSERT INTO relationship_state (id, familiarity, days_known, sessions, disclosure_depth, nickname, updated_at)
               VALUES (1, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET familiarity=excluded.familiarity, days_known=excluded.days_known,
               sessions=excluded.sessions, disclosure_depth=excluded.disclosure_depth, nickname=excluded.nickname,
               updated_at=excluded.updated_at""",
            (state.familiarity, state.days_known, state.sessions, state.disclosure_depth, state.nickname,
             state.updated_at.isoformat()),
        )
        await self._db.db.commit()


class BrainReviewer:
    """Autonomy reviewer (plan §7.7) backed by the utility tier of the brain."""

    def __init__(self, brain: Any) -> None:
        self._brain = brain

    async def review(self, slots: Sequence[InitiativeSlot], *, context: dict[str, Any] | None = None) -> ReviewerDecision:
        listing = "\n".join(f"- {s.slot_id} [{s.mind}, {s.importance}]: {s.summary}" for s in slots)
        ctx = ", ".join(f"{k}={v}" for k, v in (context or {}).items())
        try:
            raw = await self._brain.utility_json(
                [
                    {"role": "system", "content": REVIEWER_SYSTEM},
                    {"role": "user", "content": f"Context: {ctx}\nCandidates:\n{listing}"},
                ],
                REVIEWER_SCHEMA,
                purpose="initiative_review",
            )
            return ReviewerDecision.model_validate(raw)
        except Exception:
            logger.debug("initiative reviewer failed; staying quiet", exc_info=True)
            return ReviewerDecision(action="null", reason="reviewer_error")


class Companion:
    def __init__(
        self,
        *,
        reviewer: Any | None = None,
        relationship_store: RelationshipStore | None = None,
        ledger: InitiativeLedger | None = None,
        clock: Callable[[], float] = time.monotonic,
        now_fn: Callable[[], datetime] | None = None,
        initiative_level: str = "balanced",
        cooldown_min: float = 15.0,
        level_pin: int | None = None,
    ) -> None:
        self._clock = clock
        self._now_fn = now_fn or (lambda: datetime.now().astimezone())
        self.percept = PerceptState(clock=clock)
        self.scenes = SceneNoteTracker(clock=clock)
        self.mood = PADMood()
        self.openers = OpenerRingBuffer()
        self.relationship = RelationshipService(relationship_store or InMemoryRelationshipStore(), pin=level_pin)
        self.style: StyleHint | None = None
        self.camera_on = False
        self.voice_label: str | None = None
        self.quiet_until = 0.0
        self.last_speech_end: float | None = None
        self.user_speaking = False
        self.initiative_level = initiative_level
        self.engine = (
            InitiativeEngine(reviewer, ledger or InMemoryInitiativeLedger(), cooldown_s=cooldown_min * 60.0, clock=clock)
            if reviewer is not None
            else None
        )
        self._mood_at = clock()

    # ---- inputs ---------------------------------------------------------------------------------------

    def set_camera(self, on: bool) -> None:
        self.camera_on = on
        self.percept.set_camera(on)

    async def on_user_turn(self, text: str, *, lang: str | None, voice_label: str | None, route: str = "reflex") -> None:
        """Update mood (user affect) and the style target for this turn."""
        now = self._clock()
        face = self.percept.snapshot().face_affect if self.camera_on else None
        self.mood.update_from_labels(
            voice_label=voice_label, face_label=face.label if face else None, elapsed_s=now - self._mood_at
        )
        self._mood_at = now
        self.voice_label = voice_label
        self.style = compute_style_hint(
            text, route="think" if route == "think" else "reflex", lang=lang or detect_language(text)
        )

    def on_reply_done(self, mood_tag: str | None) -> None:
        if mood_tag:
            self.mood.update(reply_mood_tag=mood_tag)

    # ---- outputs --------------------------------------------------------------------------------------

    async def now_block(self, *, lang: str, lang_pin: str = "auto", memory_lines: Sequence[str] = ()) -> str:
        """Render `<now …>…</now>` (plan §7.3), capped at ~350 tokens by dropping the last lines first."""
        now = self._now_fn()
        level = await self.relationship.get_effective_level(now=now)
        head = (
            f'<now time="{now.strftime("%a %H:%M")}" lang="{lang}" lang_pin="{lang_pin}" '
            f'camera="{"on" if self.camera_on else "off"}" level="{level}">'
        )
        lines: list[str] = []
        scene = self.scenes.format_for_now()
        if scene:
            lines.append(scene)
        if self.camera_on:
            lines.extend(self.percept.perception_minutes())
        if self.voice_label and self.voice_label != "neutral":
            lines.append(f"voice: {self.voice_label}")
        lines.append(self.mood.format_for_now())
        if self.style is not None:
            lines.append(self.style.format_for_now())
        for m in memory_lines:
            lines.append(f"memory: {m}")
        body, used = [], len(head) + len("\n</now>")
        for line in lines:
            if used + len(line) + 2 > NOW_MAX_CHARS:
                break
            body.append(" " + line)
            used += len(line) + 2
        return "\n".join([head, *body, "</now>"])

    def clean_reply(self, text: str, *, level: int = 2, distress: bool = False) -> str:
        return clean_reply(text, familiarity=level, distress=distress)

    # ---- initiative -----------------------------------------------------------------------------------

    async def initiative_tick(
        self, *, pipeline_state: str, open_loops: Sequence[OpenLoopItem] = (), max_followups: int = 2
    ) -> tuple[str | None, list[int]]:
        """One evaluation. Returns (instruction to speak or None, loop ids that exceeded their follow-ups)."""
        if self.engine is None:
            return None, []
        now = self._now_fn()
        level = await self.relationship.get_effective_level(now=now)
        slots, to_drop = build_followup_slots(open_loops, now=now, max_followups=max_followups)
        night = build_late_night_slot(local_now=now, familiarity=level)
        if night is not None:
            slots.append(night)
        state = InitiativeState(
            pipeline_state=pipeline_state,
            user_speaking=self.user_speaking,
            last_speech_end_s=self.last_speech_end,
            quiet_until_s=self.quiet_until if self.quiet_until > 0 else None,
            initiative_level=self.initiative_level,  # type: ignore[arg-type]
        )
        result = await self.engine.tick(slots, state, context={"level": level, "time": now.strftime("%H:%M")})
        if result.fired and result.decision is not None:
            return result.decision.instruction, to_drop
        return None, to_drop
