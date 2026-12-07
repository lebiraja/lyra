"""Current-generation context assembly.

This preserves today's behavior: system prompt + optional emotion prompt +
recent chronological messages fitted into the token budget.
"""

from __future__ import annotations

from backend.core.emotion import EmotionState, emotion_context
from backend.memory.interfaces import (
    ContextAssembler,
    ConversationMemoryStore,
)


class HistoryContextAssembler(ContextAssembler):
    def __init__(self, store: ConversationMemoryStore, llm_max_tokens: int) -> None:
        self.store = store
        self.llm_max_tokens = llm_max_tokens

    async def assemble(
        self,
        *,
        session_id: str,
        persona_id: str,
        system_prompt: str,
        query: str | None = None,
        budget_tokens: int,
        emotion_state: EmotionState | None = None,
        emotion_confidence_threshold: float = 0.3,
    ) -> list[dict[str, str]]:
        emotion_fragment = emotion_context(
            emotion_state or EmotionState(),
            emotion_confidence_threshold,
        )

        budget_chars = (budget_tokens - self.llm_max_tokens) * 4
        budget_chars -= len(system_prompt)
        budget_chars -= len(emotion_fragment)

        history = await self.store.get_messages(session_id)
        kept: list[dict[str, str]] = []
        used = 0
        for msg in reversed(history):
            cost = len(msg["content"])
            if used + cost > budget_chars and kept:
                break
            kept.append({"role": msg["role"], "content": msg["content"]})
            used += cost
        kept.reverse()

        messages = [{"role": "system", "content": system_prompt}]
        if emotion_fragment:
            messages.append({"role": "system", "content": emotion_fragment})
        messages.extend(kept)
        return messages

