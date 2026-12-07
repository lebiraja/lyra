"""Tests for backend.core.hear and backend.core.indic_conformer."""

import asyncio
import sys

import numpy as np

from backend.core.hear import (
    HearResult,
    HearStage,
    WhisperIndicHear,
    check_transcript_sanity,
)
from backend.core.indic_conformer import IndicConformerEngine
from backend.core.stt import STTResult


class FakeWhisper:
    def __init__(self, result: STTResult) -> None:
        self.result = result
        self.calls = 0

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> STTResult:
        self.calls += 1
        return self.result


class FakeIndic:
    def __init__(self, text: str, *, fail: bool = False) -> None:
        self.text = text
        self.fail = fail
        self.calls = 0

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        self.calls += 1
        if self.fail:
            raise RuntimeError("indic crashed")
        return self.text


def _audio(seconds: float = 0.5) -> np.ndarray:
    return np.zeros(int(16000 * seconds), dtype=np.float32)


def test_protocols_and_lazy_import():
    # Importing indic_conformer must NOT import sherpa_onnx at module load
    assert "sherpa_onnx" not in sys.modules
    hear = WhisperIndicHear(FakeWhisper(STTResult("hello", "en", 0.95)))
    assert isinstance(hear, HearStage)
    assert isinstance(FakeIndic("வணக்கம்"), IndicConformerEngine)


async def test_english_high_prob_uses_whisper_only():
    whisper = FakeWhisper(STTResult("How are you doing today?", "en", 0.95))
    indic = FakeIndic("should not be called")
    hear = WhisperIndicHear(whisper, indic)

    res = await hear.transcribe(_audio())
    assert isinstance(res, HearResult)
    assert res.text == "How are you doing today?"
    assert res.language == "en"
    assert res.engine == "whisper"
    assert res.dropped is False
    assert indic.calls == 0


async def test_tamil_routes_to_indic_conformer():
    whisper = FakeWhisper(STTResult("vanakkam", "ta", 0.85))
    indic = FakeIndic("வணக்கம் எப்படி இருக்கீங்க")
    hear = WhisperIndicHear(whisper, indic)

    res = await hear.transcribe(_audio())
    assert indic.calls == 1
    assert res.text == "வணக்கம் எப்படி இருக்கீங்க"
    assert res.language == "ta"
    assert res.ratio == 1.0
    assert res.engine == "indic_conformer"
    assert res.dropped is False


async def test_low_prob_routes_to_indic_conformer_and_detects_mix():
    whisper = FakeWhisper(STTResult("hello", "en", 0.55))
    indic = FakeIndic("Today morning office-ல ரொம்ப work இருக்கு")
    hear = WhisperIndicHear(whisper, indic)

    res = await hear.transcribe(_audio())
    assert indic.calls == 1
    assert res.language == "mix"
    assert 0.1 < res.ratio < 0.6
    assert res.engine == "indic_conformer"
    assert res.dropped is False


async def test_indic_failure_falls_back_to_whisper():
    whisper = FakeWhisper(STTResult("Hello there friend", "en", 0.5))
    indic = FakeIndic("", fail=True)
    hear = WhisperIndicHear(whisper, indic)

    res = await hear.transcribe(_audio())
    assert indic.calls == 1
    assert res.text == "Hello there friend"
    assert res.engine == "whisper"
    assert res.dropped is False


async def test_empty_audio_dropped():
    whisper = FakeWhisper(STTResult("ignored", "en", 0.9))
    hear = WhisperIndicHear(whisper)
    res = await hear.transcribe(np.empty(0, dtype=np.float32))
    assert res.dropped is True
    assert res.drop_reason == "empty_audio"
    assert whisper.calls == 0


async def test_runs_in_executor_without_blocking_event_loop():
    class SlowWhisper:
        def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> STTResult:
            import time

            time.sleep(0.05)
            return STTResult("non blocking check", "en", 0.95)

    hear = WhisperIndicHear(SlowWhisper())
    ticks = 0

    async def ticker():
        nonlocal ticks
        for _ in range(5):
            await asyncio.sleep(0.01)
            ticks += 1

    t = asyncio.create_task(ticker())
    res = await hear.transcribe(_audio())
    await t
    assert ticks >= 2
    assert res.text == "non blocking check"


def test_sanity_filter_e9_cases():
    assert check_transcript_sanity("") == (True, "empty")
    assert check_transcript_sanity("   ") == (True, "empty")
    assert check_transcript_sanity("<none>") == (True, "none_token")
    assert check_transcript_sanity(" <NONE> ") == (True, "none_token")
    assert check_transcript_sanity("a") == (True, "too_short")
    assert check_transcript_sanity("Thanks for watching!") == (True, "silence_hallucination")
    assert check_transcript_sanity("thank you.") == (True, "silence_hallucination")
    assert check_transcript_sanity("yes yes yes yes") == (True, "repetition")
    assert check_transcript_sanity("aaaaaa") == (True, "repetition")
    assert check_transcript_sanity("I went to the store.") == (False, None)
    assert check_transcript_sanity("வணக்கம்") == (False, None)
