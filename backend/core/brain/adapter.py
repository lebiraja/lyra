"""`BrainLLM`: the pipeline-facing view of a `BrainClient` (D-52).

The pipeline only needs `stream_chat(messages)` yielding clean text, plus `max_tokens` and
`healthy()`. This adapter adds the control-tag routing from plan §6.4:

* it strips `[think]` / `[look]` / `[mood:x]` from the stream (first 8 tokens only),
* on `[think]` it cancels the reflex stream and re-issues once on the think tier with a deadline,
  falling back to a "short answer now" reflex re-issue when the deadline passes,
* on `[look]` it asks the pipeline (via `on_route`) for scene text and re-issues once with it.

`on_route(route)` may return extra text (e.g. a local-VLM description) that is appended as a
system message for the re-issue. It is optional: without it, tags are stripped and ignored.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, AsyncIterator, Awaitable, Callable

from backend.core.brain.base import BrainClient
from backend.core.brain.tags import ControlTagParser, ReissueGuard

OnRoute = Callable[[str], Awaitable[str | None]]

SHORT_ANSWER_NOW = "Answer briefly right now, in one or two short spoken sentences."


class BrainLLM:
    supports_routes = True

    def __init__(
        self,
        brain: BrainClient,
        *,
        max_tokens: int = 400,
        think_max_tokens: int = 544,
        think_deadline_s: float = 4.5,
    ) -> None:
        self.brain = brain
        self.max_tokens = max_tokens
        self.think_max_tokens = think_max_tokens
        self.think_deadline_s = think_deadline_s
        self.last_route = "reflex"
        self.last_mood: str | None = None

    async def healthy(self) -> bool:
        return await self.brain.health()

    async def close(self) -> None:
        closer = getattr(self.brain, "aclose", None) or getattr(self.brain, "close", None)
        if closer is not None:
            res = closer()
            if asyncio.iscoroutine(res):
                await res

    async def stream_chat(
        self,
        messages: list[dict[str, Any]],
        *,
        turn_id: str = "",
        on_route: OnRoute | None = None,
    ) -> AsyncIterator[str]:
        guard = ReissueGuard(max_reissues=1)
        parser = ControlTagParser()
        self.last_route, self.last_mood = "reflex", None
        started = time.monotonic()
        routed: str | None = None

        async for chunk in self.brain.reply_stream(messages, mode="reflex", max_tokens=self.max_tokens, turn_id=turn_id):
            text = parser.feed(chunk)
            if parser.route != "reflex" and guard.can_reissue():
                routed = parser.route
                break
            if text:
                yield text
        else:
            tail = parser.flush()
            self.last_route, self.last_mood = parser.route, parser.mood
            if tail:
                yield tail
            return

        # A route tag arrived within the first tokens: re-issue exactly once.
        guard.try_reissue()
        self.last_route, self.last_mood = routed or "reflex", parser.mood
        extra = await on_route(routed) if on_route is not None and routed else None
        follow = list(messages)
        if extra:
            follow.append({"role": "system", "content": extra})
        mode = "think" if routed == "think" else "reflex"
        remaining = max(0.1, self.think_deadline_s - (time.monotonic() - started)) if mode == "think" else None
        parser2 = ControlTagParser()
        stream = self.brain.reply_stream(
            follow, mode=mode, max_tokens=self.think_max_tokens if mode == "think" else self.max_tokens, turn_id=turn_id
        )
        try:
            async for out in _with_deadline(stream, remaining, parser2):
                yield out
        except _DeadlineHit:
            short = follow + [{"role": "system", "content": SHORT_ANSWER_NOW}]
            parser3 = ControlTagParser()
            async for chunk in self.brain.reply_stream(short, mode="reflex", max_tokens=160, turn_id=turn_id):
                text = parser3.feed(chunk)
                if text:
                    yield text
            tail = parser3.flush()
            if tail:
                yield tail
            return
        tail = parser2.flush()
        if tail:
            yield tail


class _DeadlineHit(Exception):
    pass


async def _with_deadline(stream: AsyncIterator[str], seconds: float | None, parser: ControlTagParser) -> AsyncIterator[str]:
    """Yield parsed text from `stream`; raise _DeadlineHit if no text has arrived by `seconds`."""
    it = stream.__aiter__()
    start = time.monotonic()
    got_text = False
    try:
        while True:
            timeout = None if (seconds is None or got_text) else max(0.01, seconds - (time.monotonic() - start))
            try:
                chunk = await asyncio.wait_for(it.__anext__(), timeout)
            except StopAsyncIteration:
                return
            except asyncio.TimeoutError:
                raise _DeadlineHit from None
            text = parser.feed(chunk)
            if text:
                got_text = True
                yield text
    finally:
        aclose = getattr(it, "aclose", None)
        if aclose is not None:
            await aclose()
