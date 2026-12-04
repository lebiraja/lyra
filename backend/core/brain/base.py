"""Base types, Protocol, and typed errors for BrainClient."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict

BrainMode = Literal["reflex", "think", "util"]


class BrainCapabilities(BaseModel):
    """Capabilities supported by a BrainClient implementation."""

    model_config = ConfigDict(frozen=True)

    audio_in: bool = False
    image_in: bool = False
    extended_thinking: bool = False
    prompt_cache: bool = False


class BrainMessage(BaseModel):
    """Strict text-only message passed to a BrainClient."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    role: Literal["system", "user", "assistant"]
    content: str


class BrainError(Exception):
    """Base class for all BrainClient errors."""


class BrainUnavailable(BrainError):
    """Network, DNS, TLS, 5xx, or open circuit breaker."""


class BrainTimeout(BrainError):
    """TTFT or mid-stream stall timeout exceeded."""


class BrainAuthError(BrainError):
    """HTTP 401/403 authentication or authorization failure."""


class BrainRateLimited(BrainError):
    """HTTP 429 rate limit exceeded."""

    def __init__(
        self,
        message: str = "Rate limited by brain provider",
        *,
        retry_after_s: float | None = None,
    ) -> None:
        self.retry_after_s = retry_after_s
        super().__init__(message)


class BrainRefused(BrainError):
    """Provider returned empty output or a safety/policy refusal."""


class BrainDisabled(BrainError):
    """Kill switch (BRAIN_ENABLED=false) is active."""


class SpendCapReached(BrainError):
    """Daily USD spend cap (BRAIN_DAILY_USD_CAP) reached."""


@runtime_checkable
class BrainClient(Protocol):
    """Provider-agnostic LLM brain interface."""

    @property
    def capabilities(self) -> BrainCapabilities: ...

    def reply_stream(
        self,
        messages: Sequence[BrainMessage | dict[str, Any]],
        *,
        mode: BrainMode = "reflex",
        max_tokens: int | None = None,
        turn_id: str = "",
        purpose: str = "reply",
    ) -> AsyncIterator[str]: ...

    async def utility_json(
        self,
        messages: Sequence[BrainMessage | dict[str, Any]],
        schema: dict[str, Any],
        *,
        purpose: str = "util",
    ) -> dict[str, Any]: ...

    async def health(self) -> bool: ...
