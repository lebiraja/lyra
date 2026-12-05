"""Tests for backend/core/brain/egress.py."""

from types import SimpleNamespace

import aiosqlite
import pytest
from pydantic import SecretStr

from backend.core.brain.base import BrainDisabled, BrainMessage, SpendCapReached
from backend.core.brain.egress import (
    EgressLog,
    EgressViolation,
    SpendTracker,
    build_request,
    check_enabled,
    get_api_key,
    redact_secret,
)


def test_build_request_accepts_text_only_and_hashes_body() -> None:
    built = build_request(
        [
            BrainMessage(role="system", content="You are Lyra."),
            {"role": "user", "content": "Vanakkam!"},
        ],
        model="gemini-2.5-flash",
        max_tokens=128,
    )
    assert built.payload["model"] == "gemini-2.5-flash"
    assert len(built.payload["messages"]) == 2
    assert built.bytes_out == len(built.body_bytes)
    assert len(built.body_sha256) == 64


@pytest.mark.parametrize(
    "bad_messages",
    [
        [{"role": "user", "content": b"raw bytes"}],
        [{"role": "user", "content": bytearray(b"arr")}],
        [{"role": "user", "content": memoryview(b"mem")}],
        [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "x"}}]}],
        [{"role": "user", "content": "hi", "image_url": "http://example.com/a.jpg"}],
        [{"role": "user", "content": "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQAAAQABAAD"}],
        [{"role": "user", "content": "data:audio/wav;base64,UklGRiQAAABXQVZFZm10"}],
        [{"role": "user", "content": "/9j/" + "A" * 80}],
        [{"role": "user", "content": "UklGR" + "B" * 80}],
        [{"role": "user", "content": ", ".join(f"{0.01 * i:.4f}" for i in range(20))}],
    ],
)
def test_build_request_rejects_binary_media_and_vectors(bad_messages: list[dict]) -> None:
    with pytest.raises(EgressViolation):
        build_request(bad_messages, model="gemini-2.5-flash")


def test_build_request_rejects_float_vector_in_extra() -> None:
    with pytest.raises(EgressViolation):
        build_request(
            [{"role": "user", "content": "hi"}],
            model="gemini-2.5-flash",
            extra={"embedding": [0.1] * 32},
        )


@pytest.mark.asyncio
async def test_egress_log_creates_table_and_records_metadata_only() -> None:
    async with aiosqlite.connect(":memory:") as conn:
        log = EgressLog(conn)
        await log.record(
            turn_id="turn-1",
            purpose="reply",
            provider="openai_compat",
            model="gemini-2.5-flash",
            bytes_out=256,
            tokens_in=50,
            tokens_out=20,
            cost_estimate=0.0001,
            body_sha256="abc123",
            ts="2026-12-05T01:00:00+00:00",
        )
        rows = await log.recent(10)
        assert len(rows) == 1
        assert rows[0]["turn_id"] == "turn-1"
        assert rows[0]["body_sha256"] == "abc123"
        assert "body" not in rows[0]
        assert await log.daily_spend(day_prefix="2026-12-05") == pytest.approx(0.0001)


@pytest.mark.asyncio
async def test_spend_tracker_enforces_daily_cap() -> None:
    async with aiosqlite.connect(":memory:") as conn:
        log = EgressLog(conn)
        tracker = SpendTracker(
            daily_cap_usd=0.01,
            price_in_per_mtok=1.0,
            price_out_per_mtok=2.0,
            today_fn=lambda: "2026-12-05",
        )
        await tracker.check_cap(log)

        cost = tracker.estimate_cost(tokens_in=5000, tokens_out=2500)
        assert cost == pytest.approx(0.01)

        await log.record(
            turn_id="t1",
            purpose="reply",
            provider="openai_compat",
            model="m",
            bytes_out=100,
            tokens_in=5000,
            tokens_out=2500,
            cost_estimate=cost,
            body_sha256="deadbeef",
            ts="2026-12-05T10:00:00+00:00",
        )
        with pytest.raises(SpendCapReached):
            await tracker.check_cap(log)


def test_kill_switch_and_api_key_handling() -> None:
    settings_off = SimpleNamespace(BRAIN_ENABLED=False, BRAIN_API_KEY=SecretStr("sk-super-secret"))
    with pytest.raises(BrainDisabled):
        check_enabled(settings_off)

    assert get_api_key(settings_off) == "sk-super-secret"
    assert "sk-super-secret" not in repr(settings_off.BRAIN_API_KEY)
    assert redact_secret("Bearer sk-super-secret failed", "sk-super-secret") == "Bearer [REDACTED] failed"
