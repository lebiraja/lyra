"""Tests for backend/core/resilience.py."""

import asyncio
import pytest

from backend.core.resilience import (
    CircuitBreaker,
    CircuitOpenError,
    Deadline,
    DeadlineExceeded,
    retry,
)


class FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.mark.asyncio
async def test_deadline_succeeds_before_timeout() -> None:
    async with Deadline(0.5, stage="fast"):
        await asyncio.sleep(0.01)


@pytest.mark.asyncio
async def test_deadline_raises_deadline_exceeded_with_stage() -> None:
    with pytest.raises(DeadlineExceeded) as exc_info:
        async with Deadline(0.02, stage="ttft"):
            await asyncio.sleep(0.5)
    assert exc_info.value.stage == "ttft"


@pytest.mark.asyncio
async def test_deadline_non_positive_raises_immediately() -> None:
    with pytest.raises(DeadlineExceeded) as exc_info:
        async with Deadline(0.0, stage="instant"):
            pass
    assert exc_info.value.stage == "instant"


def test_circuit_breaker_closed_to_open_to_half_open_to_closed() -> None:
    clock = FakeClock()
    cb = CircuitBreaker("brain", failures=3, window_s=60.0, open_s=30.0, clock=clock)

    assert cb.state == "closed"
    assert cb.allow_request()

    cb.record_failure("e1")
    clock.advance(10)
    cb.record_failure("e2")
    assert cb.state == "closed"

    clock.advance(10)
    cb.record_failure("e3")
    assert cb.state == "open"
    assert not cb.allow_request()

    # Before open_s elapses, stays open
    clock.advance(29.0)
    assert cb.state == "open"
    assert not cb.allow_request()

    # After open_s elapses, transitions to half_open with 1 probe
    clock.advance(1.0)
    assert cb.state == "half_open"
    assert cb.allow_request() is True
    assert cb.allow_request() is False  # second concurrent caller blocked

    # Probe succeeds -> closed
    cb.record_success()
    assert cb.state == "closed"
    assert cb.snapshot()["failures_in_window"] == 0


def test_circuit_breaker_half_open_failure_reopens() -> None:
    clock = FakeClock()
    cb = CircuitBreaker("brain", failures=2, window_s=60.0, open_s=10.0, clock=clock)

    cb.record_failure()
    cb.record_failure()
    assert cb.state == "open"

    clock.advance(10.0)
    assert cb.state == "half_open"
    assert cb.allow_request() is True

    cb.record_failure("probe_failed")
    assert cb.state == "open"
    assert not cb.allow_request()


def test_circuit_breaker_window_prunes_old_failures() -> None:
    clock = FakeClock()
    cb = CircuitBreaker("brain", failures=3, window_s=10.0, open_s=30.0, clock=clock)

    cb.record_failure()
    cb.record_failure()
    clock.advance(11.0)  # older than window_s
    cb.record_failure()
    assert cb.state == "closed"
    assert cb.snapshot()["failures_in_window"] == 1


@pytest.mark.asyncio
async def test_circuit_breaker_context_manager() -> None:
    clock = FakeClock()
    cb = CircuitBreaker("brain", failures=1, window_s=60.0, open_s=30.0, clock=clock)

    with pytest.raises(RuntimeError):
        async with cb:
            raise RuntimeError("boom")

    assert cb.state == "open"
    with pytest.raises(CircuitOpenError):
        async with cb:
            pass


@pytest.mark.asyncio
async def test_retry_succeeds_after_failures_with_jitter() -> None:
    sleeps: list[float] = []
    calls = 0

    async def fake_sleep(d: float) -> None:
        sleeps.append(d)

    async def flaky() -> str:
        nonlocal calls
        calls += 1
        if calls < 3:
            raise OSError("transient")
        return "ok"

    result = await retry(
        flaky,
        attempts=3,
        backoff=(0.2, 0.5, 1.0),
        retry_on=(OSError,),
        jitter=0.1,
        rng=lambda lo, hi: hi,  # deterministic +10%
        sleep=fake_sleep,
    )
    assert result == "ok"
    assert calls == 3
    assert sleeps == pytest.approx([0.22, 0.55])


@pytest.mark.asyncio
async def test_retry_does_not_catch_non_retry_on() -> None:
    calls = 0

    async def bad() -> None:
        nonlocal calls
        calls += 1
        raise ValueError("fatal")

    with pytest.raises(ValueError):
        await retry(bad, attempts=3, retry_on=(OSError,))
    assert calls == 1
