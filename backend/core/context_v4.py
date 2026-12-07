"""Prompt assembly for v4 (plan §7.1): cache-stable prefix first, volatile `<now>` last.

Layout per brain request:
  1. persona system prompt (+ the person profile, frozen for the session)   -> cached
  2. windowed history, text only, append-only                                -> cached incrementally
  3. the current user turn, prefixed by the `<now>` block                    -> never cached

`<now>` rides inside the final user message instead of a second system message: hosted chat APIs
treat mid-conversation system messages inconsistently, and the prefix stays byte-identical either way.
This also fixes audit §3.2 (emotion/memory fragments used to sit before the history and broke the cache).
"""

from __future__ import annotations

import logging
from typing import Any

from backend.core.companion import Companion
from backend.core.emotion import EmotionState
from backend.memory.interfaces import ContextAssembler, ConversationMemoryStore

logger = logging.getLogger(__name__)


class V4ContextAssembler(ContextAssembler):
    def __init__(
        self,
        store: ConversationMemoryStore,
        companion: Companion,
        *,
        memory: Any | None = None,
        llm_max_tokens: int = 400,
        include_archive: bool = True,
        lang_getter: Any = None,
    ) -> None:
        self.store = store
        self.companion = companion
        self.memory = memory
        self.llm_max_tokens = llm_max_tokens
        self.include_archive = include_archive
        self.lang_getter = lang_getter or (lambda: ("en", "auto"))
        self._profile_text: str | None = None  # frozen for the session (plan §6.2 step 4)

    async def _profile(self) -> str:
        if self._profile_text is None:
            text = ""
            if self.memory is not None:
                try:
                    row = await self.memory.knowledge.latest_profile()
                    text = (row or {}).get("text", "") or ""
                except Exception:
                    logger.debug("profile unavailable", exc_info=True)
            self._profile_text = text
        return self._profile_text

    async def _memory_lines(self, query: str) -> list[str]:
        if self.memory is None or not query:
            return []
        try:
            ctx = await self.memory.search.retrieve_for_prompt(query, include_archive=self.include_archive)
            return list(ctx.lines)
        except Exception:
            logger.debug("memory retrieval failed; continuing without", exc_info=True)
            return []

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
        profile = await self._profile()
        system = system_prompt + (f"\n\nWhat you know about them:\n{profile}" if profile else "")

        lang, pin = self.lang_getter()
        now_block = await self.companion.now_block(lang=lang, lang_pin=pin, memory_lines=await self._memory_lines(query or ""))

        history = await self.store.get_messages(session_id)
        current: dict[str, str] | None = None
        if history and history[-1]["role"] == "user":
            current = {"role": "user", "content": history[-1]["content"]}
            history = history[:-1]

        budget_chars = max(0, (budget_tokens - self.llm_max_tokens) * 4) - len(system) - len(now_block)
        if current is not None:
            budget_chars -= len(current["content"])
        kept: list[dict[str, str]] = []
        used = 0
        for msg in reversed(history):
            cost = len(msg["content"])
            if used + cost > budget_chars and kept:
                break
            kept.append({"role": msg["role"], "content": msg["content"]})
            used += cost
        kept.reverse()  # whole turns only: the cut never splits a message

        messages = [{"role": "system", "content": system}, *kept]
        if current is not None:
            messages.append({"role": "user", "content": f"{now_block}\n\n{current['content']}"})
        else:
            messages.append({"role": "system", "content": now_block})
        return messages
