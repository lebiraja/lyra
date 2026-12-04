"""FakeBrain test double implementing BrainClient for E8-E14/E28/E33-E36 tests."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from backend.core.brain.base import (
    BrainCapabilities,
    BrainMessage,
    BrainMode,
    BrainRefused,
)
from backend.core.brain.egress import build_request


@dataclass
class FakeBrainCall:
    kind: str
    messages: list[dict[str, str]]
    mode: BrainMode | None = None
    max_tokens: int | None = None
    turn_id: str = ""
    purpose: str = ""
    schema: dict[str, Any] | None = None


class FakeBrain:
    """Configurable BrainClient fake with latency, scripted chunks, errors, refusals, and call log."""

    def __init__(
        self,
        *,
        capabilities: BrainCapabilities | None = None,
        chunks: Sequence[str] = ("Hello", " there!"),
        scripted_replies: Sequence[Sequence[str] | BaseException] = (),
        ttft_delay_s: float = 0.0,
        chunk_delay_s: float = 0.0,
        error: BaseException | None = None,
        refuse: bool = False,
        json_result: dict[str, Any] | None = None,
        healthy: bool = True,
        validate_egress: bool = True,
    ) -> None:
        self._capabilities = capabilities or BrainCapabilities(prompt_cache=True)
        self.chunks = list(chunks)
        self._scripted: deque[list[str] | BaseException] = deque(
            item if isinstance(item, BaseException) else list(item)
            for item in scripted_replies
        )
        self.ttft_delay_s = ttft_delay_s
        self.chunk_delay_s = chunk_delay_s
        self.error = error
        self.refuse = refuse
        self.json_result = dict(json_result) if json_result is not None else {"ok": True}
        self.healthy = healthy
        self.validate_egress = validate_egress
        self.calls: list[FakeBrainCall] = []

    @property
    def capabilities(self) -> BrainCapabilities:
        return self._capabilities

    def queue_reply(self, *chunks: str) -> None:
        self._scripted.append(list(chunks))

    def queue_error(self, exc: BaseException) -> None:
        self._scripted.append(exc)

    def reset_calls(self) -> None:
        self.calls.clear()

    def _normalize(
        self, messages: Sequence[BrainMessage | Mapping[str, Any]], max_tokens: int | None = None
    ) -> list[dict[str, str]]:
        if self.validate_egress:
            built = build_request(messages, model="fake-brain", max_tokens=max_tokens)
            return built.payload["messages"]
        return [
            {"role": m.role, "content": m.content}
            if isinstance(m, BrainMessage)
            else {"role": str(m["role"]), "content": str(m["content"])}
            for m in messages
        ]

    async def reply_stream(
        self,
        messages: Sequence[BrainMessage | Mapping[str, Any]],
        *,
        mode: BrainMode = "reflex",
        max_tokens: int | None = None,
        turn_id: str = "",
        purpose: str = "reply",
    ) -> AsyncIterator[str]:
        normalized = self._normalize(messages, max_tokens=max_tokens)
        self.calls.append(
            FakeBrainCall(
                kind="reply_stream",
                messages=normalized,
                mode=mode,
                max_tokens=max_tokens,
                turn_id=turn_id,
                purpose=purpose,
            )
        )

        if self.ttft_delay_s > 0:
            await asyncio.sleep(self.ttft_delay_s)

        if self._scripted:
            next_item = self._scripted.popleft()
            if isinstance(next_item, BaseException):
                raise next_item
            to_emit = next_item
        else:
            if self.error is not None:
                raise self.error
            if self.refuse:
                raise BrainRefused("FakeBrain configured to refuse")
            to_emit = self.chunks

        if not to_emit:
            raise BrainRefused("FakeBrain empty scripted chunks")

        for idx, chunk in enumerate(to_emit):
            if idx > 0 and self.chunk_delay_s > 0:
                await asyncio.sleep(self.chunk_delay_s)
            yield chunk

    async def utility_json(
        self,
        messages: Sequence[BrainMessage | Mapping[str, Any]],
        schema: dict[str, Any],
        *,
        purpose: str = "util",
    ) -> dict[str, Any]:
        normalized = self._normalize(messages)
        self.calls.append(
            FakeBrainCall(
                kind="utility_json",
                messages=normalized,
                purpose=purpose,
                schema=dict(schema),
            )
        )
        if self.ttft_delay_s > 0:
            await asyncio.sleep(self.ttft_delay_s)
        if self.error is not None:
            raise self.error
        if self.refuse:
            raise BrainRefused("FakeBrain configured to refuse")
        return dict(self.json_result)

    async def health(self) -> bool:
        return self.healthy
