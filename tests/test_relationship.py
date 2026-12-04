"""Tests for backend/core/relationship.py."""

from datetime import UTC, datetime, timedelta

from backend.core.relationship import (
    InMemoryRelationshipStore,
    RelationshipService,
    RelationshipState,
    backfill_from_v3,
    compute_familiarity,
    effective_level,
    permissions_for_level,
)


def test_compute_familiarity_levels():
    assert compute_familiarity(days_known=0, sessions=1, disclosure_depth=0.0) == 0
    assert compute_familiarity(days_known=2, sessions=3, disclosure_depth=0.2) == 1
    assert compute_familiarity(days_known=7, sessions=10, disclosure_depth=1.0) == 2
    assert compute_familiarity(days_known=30, sessions=30, disclosure_depth=1.8) == 3
    assert compute_familiarity(days_known=90, sessions=40, disclosure_depth=2.2) == 4
    # Recent violation blocks level 4
    assert (
        compute_familiarity(
            days_known=90, sessions=40, disclosure_depth=2.2, has_recent_violation=True
        )
        == 3
    )


def test_permissions_gating():
    p0 = permissions_for_level(0, nickname="machan")
    assert not p0.can_tease
    assert not p0.can_use_nickname
    assert not p0.can_ask_feelings
    assert not p0.can_late_night_care
    assert not p0.can_tough_love

    p1 = permissions_for_level(1, nickname="machan")
    assert p1.can_tease
    assert not p1.can_use_nickname

    p2 = permissions_for_level(2, nickname="machan")
    assert p2.can_tease
    assert p2.can_use_nickname
    assert p2.can_late_night_care
    assert not p2.can_ask_feelings

    p2_no_nick = permissions_for_level(2, nickname=None)
    assert not p2_no_nick.can_use_nickname

    p3 = permissions_for_level(3, nickname="machan")
    assert p3.can_ask_feelings
    assert not p3.can_tough_love

    p4 = permissions_for_level(4, nickname="machan")
    assert p4.can_tough_love


def test_v3_backfill_and_pin_override():
    state = backfill_from_v3(sessions=35, days_known=45)
    assert state.familiarity == 3
    assert effective_level(state) == 3
    assert effective_level(state, pin=1) == 1
    assert effective_level(state, pin=4) == 4


async def test_relationship_service_violation_drop_and_recovery():
    t0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    store = InMemoryRelationshipStore(
        RelationshipState(familiarity=3, days_known=35, sessions=32, disclosure_depth=1.9)
    )
    svc = RelationshipService(store)

    assert await svc.get_effective_level(now=t0) == 3

    await svc.record_boundary_violation(now=t0)
    assert await svc.get_effective_level(now=t0 + timedelta(days=1)) == 2
    assert await svc.get_effective_level(now=t0 + timedelta(days=6, hours=23)) == 2
    # After 7 days, level recovers
    assert await svc.get_effective_level(now=t0 + timedelta(days=7, seconds=1)) == 3


async def test_relationship_service_ratchets_up_only():
    t0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    store = InMemoryRelationshipStore(
        RelationshipState(familiarity=2, days_known=10, sessions=12, disclosure_depth=1.2)
    )
    svc = RelationshipService(store)

    # Even if disclosure_depth dips, familiarity never drops below 2
    updated = await svc.record_session_end(
        days_known=11, sessions=13, disclosure_depth=0.5, now=t0
    )
    assert updated.familiarity == 2


def test_friend_settings_defaults_and_empty_pin(monkeypatch):
    from backend.config import FriendSettings

    monkeypatch.setenv("RELATIONSHIP_LEVEL_PIN", "")
    cfg = FriendSettings(_env_file=None)
    assert cfg.INITIATIVE_LEVEL == "balanced"
    assert cfg.INITIATIVE_COOLDOWN_MIN == 15
    assert cfg.RELATIONSHIP_LEVEL_PIN is None
    assert cfg.BACKCHANNEL_LEVEL == "off"

    monkeypatch.setenv("RELATIONSHIP_LEVEL_PIN", "3")
    cfg_pinned = FriendSettings(_env_file=None)
    assert cfg_pinned.RELATIONSHIP_LEVEL_PIN == 3
