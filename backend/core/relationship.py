"""Relationship familiarity levels (0-4), gating, v3 backfill, and store Protocol (persona.md §4)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, Field

FamiliarityLevel = Literal[0, 1, 2, 3, 4]

LEVEL_LABELS: dict[int, str] = {
    0: "New",
    1: "Acquainted",
    2: "Friend",
    3: "Close",
    4: "Best friend",
}

BOUNDARY_DROP_DAYS = 7


class RelationshipState(BaseModel):
    """Persisted relationship state (mirrors `relationship_state` table + violation window)."""

    familiarity: int = Field(default=0, ge=0, le=4)
    days_known: int = Field(default=0, ge=0)
    sessions: int = Field(default=0, ge=0)
    disclosure_depth: float = Field(default=0.0, ge=0.0)
    nickname: str | None = None
    violation_until: datetime | None = None
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class RelationshipPermissions(BaseModel):
    """Behavioural gates derived from the effective familiarity level."""

    level: int = Field(ge=0, le=4)
    label: str
    can_tease: bool
    can_use_nickname: bool
    can_ask_feelings: bool
    can_late_night_care: bool
    can_tough_love: bool


@runtime_checkable
class RelationshipStore(Protocol):
    """Persistence contract for relationship state (implemented over SQLite by integrator)."""

    async def load(self) -> RelationshipState: ...

    async def save(self, state: RelationshipState) -> None: ...


class InMemoryRelationshipStore:
    """In-memory fake RelationshipStore for unit tests."""

    def __init__(self, initial: RelationshipState | None = None) -> None:
        self._state = initial or RelationshipState()

    async def load(self) -> RelationshipState:
        return self._state.model_copy(deep=True)

    async def save(self, state: RelationshipState) -> None:
        self._state = state.model_copy(deep=True)


def compute_familiarity(
    *,
    days_known: int,
    sessions: int,
    disclosure_depth: float,
    has_recent_violation: bool = False,
) -> int:
    """Compute raw familiarity level 0-4 from persona.md §4 thresholds."""
    level = 0
    if sessions >= 3 and days_known >= 2:
        level = 1
    if sessions >= 10 and days_known >= 7 and disclosure_depth >= 1.0:
        level = 2
    if sessions >= 30 and days_known >= 30 and disclosure_depth >= 1.8:
        level = 3
    if days_known >= 90 and disclosure_depth >= 2.2 and not has_recent_violation:
        level = 4
    return level


def backfill_from_v3(
    *,
    sessions: int,
    days_known: int,
    now: datetime | None = None,
) -> RelationshipState:
    """Compute starting RelationshipState from v3 session history (no disclosure_depth yet)."""
    level = 0
    if sessions >= 3 and days_known >= 2:
        level = 1
    if sessions >= 10 and days_known >= 7:
        level = 2
    if sessions >= 30 and days_known >= 30:
        level = 3
    if days_known >= 90 and sessions >= 30:
        level = 4

    # Seed disclosure_depth at the level's floor so future updates don't regress it.
    depth_floors = {0: 0.0, 1: 0.4, 2: 1.0, 3: 1.8, 4: 2.2}
    return RelationshipState(
        familiarity=level,
        days_known=max(0, days_known),
        sessions=max(0, sessions),
        disclosure_depth=depth_floors[level],
        updated_at=now or datetime.now(UTC),
    )


def effective_level(
    state: RelationshipState,
    *,
    pin: int | None = None,
    now: datetime | None = None,
) -> int:
    """Return effective familiarity level accounting for pin override and active 7-day drop."""
    if pin is not None:
        return max(0, min(4, int(pin)))
    current_time = now or datetime.now(UTC)
    level = max(0, min(4, state.familiarity))
    if state.violation_until is not None and current_time < state.violation_until:
        level = max(0, level - 1)
    return level


def permissions_for_level(level: int, *, nickname: str | None = None) -> RelationshipPermissions:
    """Return behavioural permissions for a familiarity level (0-4)."""
    lvl = max(0, min(4, level))
    return RelationshipPermissions(
        level=lvl,
        label=LEVEL_LABELS[lvl],
        can_tease=lvl >= 1,
        can_use_nickname=lvl >= 2 and bool(nickname),
        can_ask_feelings=lvl >= 3,
        can_late_night_care=lvl >= 2,
        can_tough_love=lvl >= 4,
    )


class RelationshipService:
    """Manages familiarity progression, boundary-violation drops, and pin overrides."""

    def __init__(
        self,
        store: RelationshipStore,
        *,
        pin: int | None = None,
    ) -> None:
        self._store = store
        self._pin = pin

    async def get_state(self) -> RelationshipState:
        return await self._store.load()

    async def get_effective_level(self, *, now: datetime | None = None) -> int:
        state = await self._store.load()
        return effective_level(state, pin=self._pin, now=now)

    async def get_permissions(self, *, now: datetime | None = None) -> RelationshipPermissions:
        state = await self._store.load()
        lvl = effective_level(state, pin=self._pin, now=now)
        return permissions_for_level(lvl, nickname=state.nickname)

    async def record_session_end(
        self,
        *,
        days_known: int,
        sessions: int,
        disclosure_depth: float,
        now: datetime | None = None,
    ) -> RelationshipState:
        """Update metrics and ratchet familiarity upward (levels only go up naturally)."""
        current_time = now or datetime.now(UTC)
        state = await self._store.load()
        recent_violation = (
            state.violation_until is not None and current_time < state.violation_until
        )
        computed = compute_familiarity(
            days_known=days_known,
            sessions=sessions,
            disclosure_depth=disclosure_depth,
            has_recent_violation=recent_violation,
        )
        # Levels only go up (violation drop is applied dynamically in effective_level)
        new_familiarity = max(state.familiarity, computed)
        updated = state.model_copy(
            update={
                "familiarity": new_familiarity,
                "days_known": days_known,
                "sessions": sessions,
                "disclosure_depth": disclosure_depth,
                "updated_at": current_time,
            }
        )
        await self._store.save(updated)
        return updated

    async def record_boundary_violation(self, *, now: datetime | None = None) -> RelationshipState:
        """Drop effective familiarity by 1 level for 7 days."""
        current_time = now or datetime.now(UTC)
        state = await self._store.load()
        updated = state.model_copy(
            update={
                "violation_until": current_time + timedelta(days=BOUNDARY_DROP_DAYS),
                "updated_at": current_time,
            }
        )
        await self._store.save(updated)
        return updated
