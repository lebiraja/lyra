"""One TTS face for the pipeline: the local Indic-Mio service first, v3 engines only if opted in.

D-47: one voice. When the TTS service is down (breaker open, timeout, invalid PCM) the default is
`TTS_FALLBACK=text`: no audio, the UI shows text and `on_degraded("voice_degraded")` fires once.
`TTS_FALLBACK=kokoro_piper` keeps the old Kokoro/Piper router as an explicit opt-in.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable

from backend.core.pcm import PcmValidator
from backend.core.tts_client import TTSClient, TTSError

logger = logging.getLogger(__name__)


class _BreakerShim:
    """Adapts `resilience.CircuitBreaker` (allow_request) to the TTSClient's breaker protocol."""

    def __init__(self, breaker: Any) -> None:
        self._b = breaker

    def allow(self) -> bool:
        return self._b.allow_request()

    def record_success(self) -> None:
        self._b.record_success()

    def record_failure(self) -> None:
        self._b.record_failure()


class HybridTTS:
    def __init__(
        self,
        client: TTSClient | None,
        *,
        router: Any | None = None,
        breaker: Any | None = None,
        validator: PcmValidator | None = None,
        fallback: str = "text",
        on_degraded: Callable[[str], None] | None = None,
    ) -> None:
        self.client = client
        self.router = router
        self.validator = validator or PcmValidator()
        self.fallback = fallback
        self.on_degraded = on_degraded
        self.degraded = False
        self.breaker = breaker
        if client is not None and breaker is not None:
            client.breaker = _BreakerShim(breaker)

    # v3 interface (sync, executor): used only for the opt-in local engines.
    def synthesize(self, text: str, language: str = "en") -> bytes:
        if self.router is None:
            return b""
        return self.router.synthesize(text, language)

    async def synthesize_async(
        self, text: str, language: str = "en", *, emotion: str | None = None, turn_id: str = "", chunk_id: int = 0
    ) -> bytes:
        """PCM16 24 kHz for `text`, or b"" when only text mode is left."""
        if self.client is not None:
            try:
                pcm = bytearray()
                async for part in self.client.synthesize(
                    text, "Tamil" if language == "ta" else "English", emotion, turn_id=turn_id, chunk_id=chunk_id
                ):
                    pcm += part
                verdict = self.validator.validate(bytes(pcm), text)
                if verdict.valid:
                    self.degraded = False
                    return bytes(pcm)
                logger.warning("TTS PCM rejected: %s", verdict.reason)
                if self.breaker is not None:
                    self.breaker.record_failure(f"pcm:{verdict.reason}")
            except TTSError as exc:
                logger.warning("TTS service failed: %s", exc)
            except Exception:  # network surprises must never break the turn
                logger.exception("TTS service error")
                if self.breaker is not None:
                    self.breaker.record_failure("exception")

        if self.fallback == "kokoro_piper" and self.router is not None:
            return await asyncio.get_running_loop().run_in_executor(None, self.router.synthesize, text, language)

        if not self.degraded and self.on_degraded is not None:
            self.on_degraded("tts_unavailable")
        self.degraded = True
        return b""

    async def healthy(self) -> bool:
        if self.client is None:
            return self.router is not None
        try:
            info = await self.client.health()
            return info.get("mode") not in (None, "unavailable")
        except Exception:
            return False
