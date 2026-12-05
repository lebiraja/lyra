"""Smart Turn v3.2 / Tamil turn-end detection with Silero VAD and E6 silence fallback."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

import numpy as np

from backend.core.lang import LangCode
from backend.core.vad import FRAME_SAMPLES, SAMPLE_RATE, SileroVAD, TurnEvent

logger = logging.getLogger(__name__)

TurnMode = Literal["smart", "silence"]


@runtime_checkable
class VADProtocol(Protocol):
    """Frame-level VAD interface matching SileroVAD."""

    def reset(self) -> None:
        ...

    def prob(self, frame: np.ndarray) -> float:
        ...


@runtime_checkable
class SmartTurnModel(Protocol):
    """End-of-turn probability model interface."""

    def predict(self, audio: np.ndarray, sample_rate: int = SAMPLE_RATE) -> float:
        """Return end-of-turn probability P in [0.0, 1.0]."""
        ...


class OnnxSmartTurnModel:
    """Lazy ONNX wrapper for pipecat smart-turn v3.2 (EN) and smart-turn-tamil (TA/mix)."""

    MAX_WINDOW_S = 8.0

    def __init__(self, model_path: Path | str) -> None:
        import onnxruntime as ort  # lazy import

        path = Path(model_path)
        if not path.exists():
            raise FileNotFoundError(f"SmartTurn model not found: {path}")

        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        self._session = ort.InferenceSession(
            str(path), opts, providers=["CPUExecutionProvider"]
        )
        self._input_name = self._session.get_inputs()[0].name

    def predict(self, audio: np.ndarray, sample_rate: int = SAMPLE_RATE) -> float:
        samples = audio.astype(np.float32, copy=False)
        max_len = int(self.MAX_WINDOW_S * sample_rate)
        if len(samples) > max_len:
            samples = samples[-max_len:]
        elif len(samples) < max_len:
            pad = np.zeros(max_len - len(samples), dtype=np.float32)
            samples = np.concatenate([pad, samples])
        out = self._session.run(None, {self._input_name: samples.reshape(1, -1)})
        return float(np.asarray(out[0]).reshape(-1)[0])


def should_end_turn(
    prob: float,
    threshold: float,
    pause_s: float,
    *,
    min_pause_s: float = 0.2,
    silence_cap_s: float = 1.5,
    utterance_s: float = 0.0,
    utterance_cap_s: float = 28.0,
) -> bool:
    """Decide whether the current utterance has ended.

    Rules (plan §6.3, E7):
    - Hard cap: utterance_s >= 28.0 s -> True
    - Hard cap: pause_s >= 1.5 s -> True
    - Semantic turn end: pause_s >= 0.2 s and prob >= threshold -> True
    """
    if utterance_s >= utterance_cap_s:
        return True
    if pause_s >= silence_cap_s:
        return True
    if pause_s >= min_pause_s and prob >= threshold:
        return True
    return False


@dataclass
class SmartTurnDetector:
    """Streaming turn detector combining Silero VAD with SmartTurn v3.2 / Tamil.

    Automatically falls back to plain silence detection (0.9 s) if mode='silence'
    or if a required SmartTurn model is unavailable / fails (row E6).
    """

    vad: VADProtocol
    en_model: SmartTurnModel | None = None
    ta_model: SmartTurnModel | None = None
    mode: TurnMode = "smart"
    lang: LangCode = "en"
    threshold_en: float = 0.5
    threshold_ta: float = 0.5
    vad_threshold: float = 0.5
    min_speech_s: float = 0.25
    pre_roll_s: float = 0.3
    min_pause_s: float = 0.2
    hard_silence_cap_s: float = 1.5
    fallback_silence_s: float = 0.9
    max_utterance_s: float = 28.0

    active_mode: TurnMode = field(init=False)
    degraded_reason: str | None = field(init=False, default=None)

    _buf: np.ndarray = field(default_factory=lambda: np.empty(0, dtype=np.float32))
    _pre_roll: list[np.ndarray] = field(default_factory=list)
    _speech: list[np.ndarray] = field(default_factory=list)
    _in_speech: bool = False
    _speech_frames: int = 0
    _silence_frames: int = 0
    _started_emitted: bool = False

    def __post_init__(self) -> None:
        if self.mode == "silence":
            self.active_mode = "silence"
        elif self.en_model is None and self.ta_model is None:
            self.active_mode = "silence"
            self.degraded_reason = "smart_turn_models_unavailable"
            logger.warning("SmartTurn models unavailable; falling back to silence mode (%.2fs)", self.fallback_silence_s)
        else:
            self.active_mode = "smart"

    @classmethod
    def from_paths(
        cls,
        vad: VADProtocol | Path,
        en_model_path: Path | str | None = None,
        ta_model_path: Path | str | None = None,
        *,
        mode: TurnMode = "smart",
        lang: LangCode = "en",
        threshold_en: float = 0.5,
        threshold_ta: float = 0.5,
        vad_threshold: float = 0.5,
        min_speech_s: float = 0.25,
        pre_roll_s: float = 0.3,
        min_pause_s: float = 0.2,
        hard_silence_cap_s: float = 1.5,
        fallback_silence_s: float = 0.9,
        max_utterance_s: float = 28.0,
    ) -> SmartTurnDetector:
        """Construct detector from model paths, falling back to silence mode on E6 load failure."""
        vad_impl = SileroVAD(Path(vad)) if isinstance(vad, (Path, str)) else vad
        en_model: SmartTurnModel | None = None
        ta_model: SmartTurnModel | None = None
        degraded: str | None = None
        resolved_mode: TurnMode = mode

        if mode == "smart":
            try:
                if en_model_path is not None:
                    en_model = OnnxSmartTurnModel(en_model_path)
                if ta_model_path is not None:
                    ta_model = OnnxSmartTurnModel(ta_model_path)
                if en_model is None and ta_model is None:
                    resolved_mode = "silence"
                    degraded = "smart_turn_no_model_paths"
            except Exception as exc:
                logger.warning("SmartTurn model load failed (%s); falling back to silence mode", exc)
                en_model = None
                ta_model = None
                resolved_mode = "silence"
                degraded = f"smart_turn_load_failed: {exc}"

        det = cls(
            vad=vad_impl,
            en_model=en_model,
            ta_model=ta_model,
            mode=resolved_mode,
            lang=lang,
            threshold_en=threshold_en,
            threshold_ta=threshold_ta,
            vad_threshold=vad_threshold,
            min_speech_s=min_speech_s,
            pre_roll_s=pre_roll_s,
            min_pause_s=min_pause_s,
            hard_silence_cap_s=hard_silence_cap_s,
            fallback_silence_s=fallback_silence_s,
            max_utterance_s=max_utterance_s,
        )
        if degraded is not None:
            det.degraded_reason = degraded
        return det

    def set_language(self, lang: LangCode) -> None:
        """Update the last user language ('en', 'ta', or 'mix') for model selection."""
        self.lang = lang

    def reset(self) -> None:
        self.vad.reset()
        self._buf = np.empty(0, dtype=np.float32)
        self._pre_roll.clear()
        self._speech.clear()
        self._in_speech = False
        self._speech_frames = 0
        self._silence_frames = 0
        self._started_emitted = False

    def _select_model_and_threshold(self) -> tuple[SmartTurnModel | None, float]:
        if self.lang in ("ta", "mix"):
            model = self.ta_model if self.ta_model is not None else self.en_model
            return model, self.threshold_ta
        model = self.en_model if self.en_model is not None else self.ta_model
        return model, self.threshold_en

    def _emit_utterance(self, events: list[TurnEvent]) -> None:
        utterance = np.concatenate(self._speech)
        events.append(TurnEvent("utterance", audio=utterance))
        self._in_speech = False
        self._speech = []
        self._speech_frames = 0
        self._silence_frames = 0
        self._started_emitted = False
        self._pre_roll.clear()

    def process(self, pcm: np.ndarray) -> list[TurnEvent]:
        """Feed float32 mono 16 kHz samples; returns zero or more TurnEvents."""
        events: list[TurnEvent] = []
        if pcm.size == 0:
            return events
        self._buf = np.concatenate([self._buf, pcm])

        frame_s = FRAME_SAMPLES / SAMPLE_RATE
        min_speech_frames = max(1, int(self.min_speech_s / frame_s))
        pre_roll_frames = max(1, int(self.pre_roll_s / frame_s))

        while len(self._buf) >= FRAME_SAMPLES:
            frame = self._buf[:FRAME_SAMPLES]
            self._buf = self._buf[FRAME_SAMPLES:]
            p = self.vad.prob(frame)

            if not self._in_speech:
                self._pre_roll.append(frame)
                if len(self._pre_roll) > pre_roll_frames:
                    self._pre_roll.pop(0)
                if p >= self.vad_threshold:
                    self._speech_frames += 1
                    if self._speech_frames >= min_speech_frames:
                        self._in_speech = True
                        self._speech = list(self._pre_roll)
                        self._silence_frames = 0
                        if not self._started_emitted:
                            self._started_emitted = True
                            events.append(TurnEvent("speech_start"))
                else:
                    self._speech_frames = 0
            else:
                self._speech.append(frame)
                if p < self.vad_threshold * 0.7:
                    self._silence_frames += 1
                else:
                    self._silence_frames = 0

                pause_s = self._silence_frames * frame_s
                utterance_s = len(self._speech) * frame_s

                if utterance_s >= self.max_utterance_s:
                    self._emit_utterance(events)
                    continue

                if self.active_mode == "silence":
                    if pause_s >= self.fallback_silence_s:
                        self._emit_utterance(events)
                    continue

                if pause_s >= self.hard_silence_cap_s:
                    self._emit_utterance(events)
                    continue

                if self._silence_frames > 0 and pause_s >= self.min_pause_s:
                    model, theta = self._select_model_and_threshold()
                    if model is None:
                        if pause_s >= self.fallback_silence_s:
                            self._emit_utterance(events)
                        continue
                    try:
                        prob = model.predict(np.concatenate(self._speech), SAMPLE_RATE)
                    except Exception as exc:
                        logger.warning("SmartTurn predict failed (%s); falling back to silence", exc)
                        self.active_mode = "silence"
                        self.degraded_reason = f"smart_turn_runtime_error: {exc}"
                        if pause_s >= self.fallback_silence_s:
                            self._emit_utterance(events)
                        continue

                    if should_end_turn(
                        prob,
                        theta,
                        pause_s,
                        min_pause_s=self.min_pause_s,
                        silence_cap_s=self.hard_silence_cap_s,
                        utterance_s=utterance_s,
                        utterance_cap_s=self.max_utterance_s,
                    ):
                        self._emit_utterance(events)

        return events
