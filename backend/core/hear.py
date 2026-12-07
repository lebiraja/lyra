"""HearStage abstraction: Whisper + IndicConformer routing and E9 sanity filter."""

from __future__ import annotations

import asyncio
import logging
import re
from concurrent.futures import Executor
from typing import Protocol, runtime_checkable

import numpy as np
from pydantic import BaseModel

from backend.core.indic_conformer import IndicConformerEngine
from backend.core.lang import LangCode, detect_language, script_ratio
from backend.core.stt import STTResult

logger = logging.getLogger(__name__)

# Known Whisper/ASR silence-hallucination phrases (lowercased, punctuation-stripped).
SILENCE_HALLUCINATIONS: frozenset[str] = frozenset(
    {
        "thanks for watching",
        "thank you for watching",
        "thank you",
        "thanks",
        "please subscribe",
        "like and subscribe",
        "subscribe",
        "bye",
        "you",
        "subtitles by",
        "transcribed by",
        "amara.org",
    }
)

_PUNCT_STRIP_RE = re.compile(r"^[\s.,!?;:\"'`…\-–—]+|[\s.,!?;:\"'`…\-–—]+$")


class HearResult(BaseModel):
    """Result of the hearing stage for one utterance."""

    text: str = ""
    language: LangCode = "en"
    ratio: float = 0.0
    confidence: float = 0.0
    engine: str = "whisper"
    dropped: bool = False
    drop_reason: str | None = None


@runtime_checkable
class HearStage(Protocol):
    """Async hearing interface (local ASR or native-audio brain)."""

    async def transcribe(self, pcm_float32_16k: np.ndarray) -> HearResult:
        ...


@runtime_checkable
class WhisperEngine(Protocol):
    """Sync Whisper-compatible STT engine (run in an executor)."""

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> STTResult:
        ...


def _word_repetition_ratio(words: list[str]) -> float:
    if len(words) < 3:
        return 0.0
    unique = len(set(w.casefold() for w in words))
    return (len(words) - unique) / len(words)


def check_transcript_sanity(text: str) -> tuple[bool, str | None]:
    """Return (dropped, reason) according to failure-matrix row E9.

    Drops transcripts that are:
    - empty or whitespace-only
    - '<none>' (case-insensitive)
    - shorter than 2 characters
    - repetition ratio > 0.5
    - known silence-hallucination phrases
    """
    stripped = text.strip()
    if not stripped:
        return True, "empty"

    lowered = stripped.casefold()
    if lowered == "<none>":
        return True, "none_token"

    if len(stripped) < 2:
        return True, "too_short"

    normalized = _PUNCT_STRIP_RE.sub("", lowered)
    if not normalized or normalized in SILENCE_HALLUCINATIONS:
        return True, "silence_hallucination"

    words = stripped.split()
    if _word_repetition_ratio(words) > 0.5:
        return True, "repetition"

    if len(words) == 1 and len(normalized) >= 6:
        char_rep = (len(normalized) - len(set(normalized))) / len(normalized)
        if char_rep > 0.5 and len(set(normalized)) <= 2:
            return True, "repetition"

    return False, None


class WhisperIndicHear:
    """Profile H/B HearStage: Whisper for EN + LID, IndicConformer for TA/low-prob.

    Runs blocking ASR calls in an executor so the asyncio event loop is never blocked.
    Final language classification comes from `backend.core.lang` on the transcript.
    """

    def __init__(
        self,
        whisper: WhisperEngine,
        indic: IndicConformerEngine | None = None,
        *,
        lang_prob_threshold: float = 0.7,
        executor: Executor | None = None,
    ) -> None:
        self.whisper = whisper
        self.indic = indic
        self.lang_prob_threshold = lang_prob_threshold
        self.executor = executor

    async def transcribe(self, pcm_float32_16k: np.ndarray) -> HearResult:
        if pcm_float32_16k.size == 0:
            return HearResult(
                text="",
                language="en",
                ratio=0.0,
                confidence=0.0,
                engine="none",
                dropped=True,
                drop_reason="empty_audio",
            )

        loop = asyncio.get_running_loop()
        w_res: STTResult = await loop.run_in_executor(
            self.executor, self.whisper.transcribe, pcm_float32_16k, 16000
        )

        text = (w_res.text or "").strip()
        engine = "whisper"
        confidence = float(w_res.language_probability)

        needs_indic = (
            self.indic is not None
            and (w_res.language == "ta" or w_res.language_probability < self.lang_prob_threshold)
        )
        if needs_indic and self.indic is not None:
            try:
                indic_text = await loop.run_in_executor(
                    self.executor, self.indic.transcribe, pcm_float32_16k, 16000
                )
                indic_text = (indic_text or "").strip()
                if indic_text:
                    text = indic_text
                    engine = "indic_conformer"
            except Exception:
                logger.exception("IndicConformer failed; falling back to Whisper transcript")

        dropped, reason = check_transcript_sanity(text)
        ratio = script_ratio(text)
        language = detect_language(text)

        return HearResult(
            text="" if dropped else text,
            language=language,
            ratio=ratio,
            confidence=confidence,
            engine=engine,
            dropped=dropped,
            drop_reason=reason,
        )
