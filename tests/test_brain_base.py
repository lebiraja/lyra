"""Tests for backend/core/brain/base.py."""

from collections.abc import AsyncIterator, Sequence
from typing import Any

import pytest
from pydantic import ValidationError

from backend.core.brain.base import (
    BrainAuthError,
    BrainCapabilities,
    BrainClient,
    BrainDisabled,
    BrainError,
    BrainMessage,
    BrainMode,
    BrainRateLimited,
    BrainRefused,
    BrainTimeout,
    BrainUnavailable,
    SpendCapReached,
)


def test_capabilities_defaults_and_frozen() -> None:
    caps = BrainCapabilities()
    assert caps.audio_in is False
    assert caps.image_in is False
    assert caps.extended_thinking is False
    assert caps.prompt_cache is False
    with pytest.raises(ValidationError):
        caps.audio_in = True  # type: ignore[misc]


def test_brain_message_forbids_extra_and_non_str() -> None:
    msg = BrainMessage(role="user", content="hello")
    assert msg.role == "user"
    assert msg.content == "hello"

    with pytest.raises(ValidationError):
        BrainMessage(role="user", content=b"bytes")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        BrainMessage(role="user", content="hi", extra_field=123)  # type: ignore[call-arg]


def test_error_hierarchy_and_rate_limit_retry_after() -> None:
    for err_cls in (
        BrainUnavailable,
        BrainTimeout,
        BrainAuthError,
        BrainRateLimited,
        BrainRefused,
        BrainDisabled,
        SpendCapReached,
    ):
        assert issubclass(err_cls, BrainError)

    rl = BrainRateLimited("slow down", retry_after_s=12.5)
    assert rl.retry_after_s == 12.5


def test_brain_client_protocol_runtime_checkable() -> None:
    class DummyBrain:
        @property
        def capabilities(self) -> BrainCapabilities:
            return BrainCapabilities(prompt_cache=True)

        async def reply_stream(
            self,
            messages: Sequence[BrainMessage | dict[str, Any]],
            *,
            mode: BrainMode = "reflex",
            max_tokens: int | None = None,
            turn_id: str = "",
            purpose: str = "reply",
        ) -> AsyncIterator[str]:
            yield "hi"

        async def utility_json(
            self,
            messages: Sequence[BrainMessage | dict[str, Any]],
            schema: dict[str, Any],
            *,
            purpose: str = "util",
        ) -> dict[str, Any]:
            return {"ok": True}

        async def health(self) -> bool:
            return True

    assert isinstance(DummyBrain(), BrainClient)
