"""Tests for backend.core.turn_detect (SmartTurn, language routing, caps, E6 fallback)."""

from pathlib import Path

import numpy as np

from backend.core.turn_detect import SmartTurnDetector, should_end_turn
from backend.core.vad import FRAME_SAMPLES, SAMPLE_RATE


class ScriptedVAD:
    def __init__(self, probs: list[float]) -> None:
        self.probs = list(probs)
        self.resets = 0

    def reset(self) -> None:
        self.resets += 1

    def prob(self, frame: np.ndarray) -> float:
        return self.probs.pop(0) if self.probs else 0.0


class FakeSmartTurnModel:
    def __init__(self, probs: list[float] | float, *, fail: bool = False) -> None:
        self.probs = [probs] if isinstance(probs, float) else list(probs)
        self.default = probs if isinstance(probs, float) else (probs[-1] if probs else 0.0)
        self.fail = fail
        self.calls = 0

    def predict(self, audio: np.ndarray, sample_rate: int = SAMPLE_RATE) -> float:
        self.calls += 1
        if self.fail:
            raise RuntimeError("inference boom")
        return self.probs.pop(0) if self.probs else self.default


def _frames(n: int) -> np.ndarray:
    return np.zeros(FRAME_SAMPLES * n, dtype=np.float32)


def test_should_end_turn_decision_function():
    # Below 200ms pause: never ends on probability alone
    assert should_end_turn(0.99, 0.5, 0.15) is False
    # >= 200ms pause and prob >= theta -> True
    assert should_end_turn(0.5, 0.5, 0.20) is True
    assert should_end_turn(0.49, 0.5, 0.20) is False
    # Hard silence cap 1.5s -> True regardless of prob
    assert should_end_turn(0.0, 0.9, 1.50) is True
    # Hard utterance cap 28s -> True regardless of pause or prob
    assert should_end_turn(0.0, 0.9, 0.0, utterance_s=28.0) is True


def test_smart_turn_selects_model_by_language():
    # 2 frames speech (0.064s), then 8 frames silence (~0.256s > 0.2s)
    vad = ScriptedVAD([0.9] * 4 + [0.0] * 10)
    en_model = FakeSmartTurnModel(0.1)
    ta_model = FakeSmartTurnModel(0.8)

    det = SmartTurnDetector(
        vad=vad,
        en_model=en_model,
        ta_model=ta_model,
        lang="ta",
        min_speech_s=0.064,
        pre_roll_s=0.064,
    )
    events = det.process(_frames(14))
    assert [e.kind for e in events] == ["speech_start", "utterance"]
    assert ta_model.calls >= 1
    assert en_model.calls == 0

    # Switch to English -> uses en_model
    vad2 = ScriptedVAD([0.9] * 4 + [0.0] * 10)
    en_model2 = FakeSmartTurnModel(0.9)
    ta_model2 = FakeSmartTurnModel(0.1)
    det2 = SmartTurnDetector(
        vad=vad2,
        en_model=en_model2,
        ta_model=ta_model2,
        lang="en",
        min_speech_s=0.064,
        pre_roll_s=0.064,
    )
    events2 = det2.process(_frames(14))
    assert [e.kind for e in events2] == ["speech_start", "utterance"]
    assert en_model2.calls >= 1
    assert ta_model2.calls == 0

    # 'mix' routes to Tamil model
    det2.set_language("mix")
    assert det2._select_model_and_threshold()[0] is ta_model2


def test_hard_silence_cap_1_5s_even_when_model_says_incomplete():
    # 4 speech frames, then 50 silence frames (50 * 32ms = 1.6s > 1.5s)
    vad = ScriptedVAD([0.9] * 4 + [0.0] * 50)
    en_model = FakeSmartTurnModel(0.05)  # never predicts turn end
    det = SmartTurnDetector(
        vad=vad,
        en_model=en_model,
        min_speech_s=0.064,
        pre_roll_s=0.064,
    )
    events = det.process(_frames(54))
    assert [e.kind for e in events] == ["speech_start", "utterance"]


def test_hard_utterance_cap_28s():
    frame_s = FRAME_SAMPLES / SAMPLE_RATE
    frames_28s = int(28.0 / frame_s) + 2
    vad = ScriptedVAD([0.9] * frames_28s)
    det = SmartTurnDetector(
        vad=vad,
        en_model=FakeSmartTurnModel(0.0),
        min_speech_s=0.064,
        pre_roll_s=0.064,
        max_utterance_s=28.0,
    )
    events = det.process(_frames(frames_28s))
    assert events[0].kind == "speech_start"
    assert events[1].kind == "utterance"
    assert events[1].audio is not None
    assert len(events[1].audio) >= int(28.0 * SAMPLE_RATE)


def test_e6_fallback_to_silence_mode_on_missing_model():
    vad = ScriptedVAD([0.9] * 4 + [0.0] * 35)
    det = SmartTurnDetector.from_paths(
        vad=vad,
        en_model_path=Path("/nonexistent/smart-turn-v3.2-cpu.onnx"),
        ta_model_path=Path("/nonexistent/smart-turn-tamil.onnx"),
        mode="smart",
        min_speech_s=0.064,
        pre_roll_s=0.064,
        fallback_silence_s=0.9,
    )
    assert det.active_mode == "silence"
    assert det.degraded_reason is not None

    # 35 * 32ms = 1.12s > 0.9s -> emits utterance via silence fallback
    events = det.process(_frames(39))
    assert [e.kind for e in events] == ["speech_start", "utterance"]
