"""Provider-agnostic brain interface package for Lyra v4."""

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

from backend.core.brain.factory import make_brain
from backend.core.brain.local_llama import LocalLlamaBrain
from backend.core.brain.openai_compat import OpenAICompatBrain

__all__ = [
    "BrainAuthError",
    "BrainCapabilities",
    "BrainClient",
    "BrainDisabled",
    "BrainError",
    "BrainMessage",
    "BrainMode",
    "BrainRateLimited",
    "BrainRefused",
    "BrainTimeout",
    "BrainUnavailable",
    "LocalLlamaBrain",
    "OpenAICompatBrain",
    "SpendCapReached",
    "make_brain",
]
