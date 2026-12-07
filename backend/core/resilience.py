"""Resilience primitives for Lyra v4 (plan §16.1): Deadline, CircuitBreaker, retry."""

from __future__ import annotations

import asyncio
import random
import time
from collections import deque
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, Literal, TypeVar

T = TypeVar("T")
BreakerState = Literal["closed", "open", "half_open"]


class DeadlineExceeded(Exception):
    """Raised when an operation exceeds its Deadline."""

    def __init__(self, stage: str = "unknown", seconds: float | None = None) -> None:
        self.stage = stage
        self.seconds = seconds
        detail = f" ({seconds}s)" if seconds is not None else ""
        super().__init__(f"Deadline exceeded at stage '{stage}'{detail}")


class CircuitOpenError(Exception):
    """Raised when a CircuitBreaker is open (or half-open probe already in flight)."""

    def __init__(self, name: str, state: BreakerState = "open") -> None:
        self.name = name
        self.state = state
        super().__init__(f"Circuit breaker '{name}' is {state}")


class Deadline:
    """Async context manager that cancels the inner task and raises DeadlineExceeded(stage)."""

    def __init__(self, seconds: float, stage: str = "unknown") -> None:
        self.seconds = seconds
        self.stage = stage
        self._cm: asyncio.Timeout | None = None

    async def __aenter__(self) -> Deadline:
        if self.seconds <= 0:
            raise DeadlineExceeded(self.stage, self.seconds)
        self._cm = asyncio.timeout(self.seconds)
        await self._cm.__aenter__()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: Any,
    ) -> bool:
        assert self._cm is not None
        try:
            await self._cm.__aexit__(exc_type, exc_val, exc_tb)
        except TimeoutError as err:
            raise DeadlineExceeded(self.stage, self.seconds) from err
        return False


class CircuitBreaker:
    """Sliding-window circuit breaker: closed -> open -> half_open (1 probe)."""

    def __init__(
        self,
        name: str,
        failures: int = 3,
        window_s: float = 60.0,
        open_s: float = 30.0,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if failures < 1:
            raise ValueError("failures must be >= 1")
        self.name = name
        self.failures = failures
        self.window_s = window_s
        self.open_s = open_s
        self._clock = clock

        self._state: BreakerState = "closed"
        self._failure_times: deque[float] = deque()
        self._opened_at: float | None = None
        self._probe_in_flight: bool = False
        self._open_reason: str | None = None

    def _prune(self, now: float) -> None:
        cutoff = now - self.window_s
        while self._failure_times and self._failure_times[0] < cutoff:
            self._failure_times.popleft()

    @property
    def state(self) -> BreakerState:
        if self._state == "open" and self._opened_at is not None:
            if (self._clock() - self._opened_at) >= self.open_s:
                self._state = "half_open"
                self._probe_in_flight = False
        return self._state

    def allow_request(self) -> bool:
        current = self.state
        if current == "closed":
            return True
        if current == "open":
            return False
        # half_open: allow exactly one probe
        if self._probe_in_flight:
            return False
        self._probe_in_flight = True
        return True

    def record_success(self) -> None:
        self._state = "closed"
        self._failure_times.clear()
        self._opened_at = None
        self._probe_in_flight = False
        self._open_reason = None

    def record_failure(self, reason: str | None = None) -> None:
        now = self._clock()
        current = self.state
        if current == "half_open":
            self._trip(now, reason)
            return
        self._failure_times.append(now)
        self._prune(now)
        if len(self._failure_times) >= self.failures:
            self._trip(now, reason)

    def force_open(self, reason: str | None = None) -> None:
        self._trip(self._clock(), reason)

    def reset(self) -> None:
        self.record_success()

    def _trip(self, now: float, reason: str | None) -> None:
        self._state = "open"
        self._opened_at = now
        self._probe_in_flight = False
        if reason is not None:
            self._open_reason = reason

    def snapshot(self) -> dict[str, Any]:
        now = self._clock()
        current = self.state
        self._prune(now)
        return {
            "name": self.name,
            "state": current,
            "failures_in_window": len(self._failure_times),
            "failures_threshold": self.failures,
            "window_s": self.window_s,
            "open_s": self.open_s,
            "probe_in_flight": self._probe_in_flight,
            "open_reason": self._open_reason,
        }

    async def __aenter__(self) -> CircuitBreaker:
        if not self.allow_request():
            raise CircuitOpenError(self.name, self.state)
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: Any,
    ) -> bool:
        if exc_type is None:
            self.record_success()
            return False
        if issubclass(exc_type, asyncio.CancelledError):
            if self._state == "half_open":
                self._probe_in_flight = False
            return False
        self.record_failure(str(exc_val) if exc_val else exc_type.__name__)
        return False


async def retry(
    fn: Callable[[], Awaitable[T]],
    attempts: int = 3,
    backoff: Sequence[float] = (0.2, 0.5, 1.0),
    *,
    retry_on: tuple[type[BaseException], ...] = (Exception,),
    jitter: float = 0.2,
    rng: Callable[[float, float], float] = random.uniform,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> T:
    """Retry an idempotent async callable with jittered backoff."""
    if attempts < 1:
        raise ValueError("attempts must be >= 1")

    last_exc: BaseException | None = None
    for idx in range(attempts):
        try:
            return await fn()
        except asyncio.CancelledError:
            raise
        except retry_on as exc:
            last_exc = exc
            if idx == attempts - 1:
                raise
            base = backoff[min(idx, len(backoff) - 1)] if backoff else 0.0
            factor = 1.0 + (rng(-jitter, jitter) if jitter > 0 else 0.0)
            delay = max(0.0, base * factor)
            if delay > 0:
                await sleep(delay)

    assert last_exc is not None
    raise last_exc
