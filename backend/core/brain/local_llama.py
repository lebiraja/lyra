"""Local llama.cpp BrainClient adapter wrapping backend/core/llm.py."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any

from backend.core.brain.base import (
    BrainCapabilities,
    BrainMessage,
    BrainMode,
    BrainRefused,
    BrainUnavailable,
)
from backend.core.brain.egress import build_request
from backend.core.llm import LLMClient


class LocalLlamaBrain:
    """Adapter exposing the existing LLMClient through the BrainClient interface."""

    def __init__(self, llm: LLMClient) -> None:
        self._llm = llm
        self._capabilities = BrainCapabilities(
            audio_in=False,
            image_in=False,
            extended_thinking=False,
            prompt_cache=False,
        )

    @classmethod
    def from_settings(cls, settings: Any) -> LocalLlamaBrain:
        llm = LLMClient(
            base_url=str(getattr(settings, "LLM_BASE_URL", "http://localhost:2380/v1")),
            model=str(getattr(settings, "LLM_MODEL", "qwen3-4b-instruct-2507")),
            max_tokens=int(getattr(settings, "LLM_MAX_TOKENS", 400)),
            temperature=float(getattr(settings, "LLM_TEMPERATURE", 0.7)),
        )
        return cls(llm)

    @property
    def capabilities(self) -> BrainCapabilities:
        return self._capabilities

    async def reply_stream(
        self,
        messages: Sequence[BrainMessage | Mapping[str, Any]],
        *,
        mode: BrainMode = "reflex",
        max_tokens: int | None = None,
        turn_id: str = "",
        purpose: str = "reply",
    ) -> AsyncIterator[str]:
        del mode, turn_id, purpose  # local adapter ignores mode and egress metadata
        built = build_request(messages, model=self._llm.model, max_tokens=max_tokens)
        try:
            async for chunk in self._llm.stream_chat(built.payload["messages"]):
                yield chunk
        except Exception as exc:
            raise BrainUnavailable(f"Local llama stream failed: {exc}") from exc

    async def utility_json(
        self,
        messages: Sequence[BrainMessage | Mapping[str, Any]],
        schema: dict[str, Any],
        *,
        purpose: str = "util",
    ) -> dict[str, Any]:
        del schema, purpose
        chunks: list[str] = []
        async for delta in self.reply_stream(messages, mode="util"):
            chunks.append(delta)
        raw = "".join(chunks).strip()
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

        repair_messages = [
            *messages,
            {"role": "assistant", "content": raw},
            {"role": "user", "content": "Return only a valid JSON object."},
        ]
        chunks2: list[str] = []
        async for delta in self.reply_stream(repair_messages, mode="util"):
            chunks2.append(delta)
        repaired = "".join(chunks2).strip()
        try:
            parsed2 = json.loads(repaired)
            if isinstance(parsed2, dict):
                return parsed2
        except json.JSONDecodeError as exc:
            raise BrainRefused("Local llama returned invalid JSON after repair retry") from exc
        raise BrainRefused("Local llama returned non-object JSON after repair retry")

    async def health(self) -> bool:
        return await self._llm.healthy()

    async def close(self) -> None:
        await self._llm.close()
