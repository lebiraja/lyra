"""Factory for constructing a BrainClient from settings."""

from __future__ import annotations

from typing import Any

import httpx

from backend.core.brain.base import BrainClient
from backend.core.brain.egress import EgressLog
from backend.core.brain.local_llama import LocalLlamaBrain
from backend.core.brain.openai_compat import OpenAICompatBrain
from backend.core.resilience import CircuitBreaker


def make_brain(
    settings: Any,
    egress_log: EgressLog | None = None,
    *,
    breaker: CircuitBreaker | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> BrainClient:
    """Create a BrainClient based on settings.BRAIN_PROVIDER."""
    provider = str(getattr(settings, "BRAIN_PROVIDER", "openai_compat")).strip().lower()
    if provider == "openai_compat":
        return OpenAICompatBrain(
            settings=settings,
            egress_log=egress_log,
            breaker=breaker,
            transport=transport,
        )
    if provider == "local_llama":
        return LocalLlamaBrain.from_settings(settings)
    if provider == "anthropic":
        raise NotImplementedError(
            "Anthropic provider is not implemented yet; use BRAIN_PROVIDER=openai_compat or local_llama."
        )
    raise ValueError(f"Unknown BRAIN_PROVIDER: {provider!r}")
