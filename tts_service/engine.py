"""TTS engines, VRAM-aware mode selection, and mood->emotion mapping.

This module is importable WITHOUT torch installed.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

import numpy as np

VRAMMode = Literal["gpu_bf16", "gpu_int8", "unavailable"]

GB_BYTES = 1024**3
BF16_MIN_FREE_BYTES = int(1.6 * GB_BYTES)
INT8_MIN_FREE_BYTES = int(1.0 * GB_BYTES)

INDIC_EMOTIONS = frozenset({"happy", "sad", "angry", "surprise"})
ENGLISH_EMOTIONS = frozenset({"happy", "sad", "confused", "whisper", "enunciated"})

_MOOD_MAP_INDIC: dict[str, str] = {
    "happy": "happy",
    "joy": "happy",
    "excited": "happy",
    "warm": "happy",
    "sad": "sad",
    "down": "sad",
    "tired": "sad",
    "anxious": "sad",
    "angry": "angry",
    "frustrated": "angry",
    "annoyed": "angry",
    "surprise": "surprise",
    "surprised": "surprise",
    "amazed": "surprise",
}

_MOOD_MAP_ENGLISH: dict[str, str] = {
    "happy": "happy",
    "joy": "happy",
    "excited": "happy",
    "warm": "happy",
    "surprised": "happy",
    "sad": "sad",
    "down": "sad",
    "tired": "sad",
    "confused": "confused",
    "anxious": "confused",
    "worried": "confused",
    "uncertain": "confused",
    "whisper": "whisper",
    "calm": "whisper",
    "soft": "whisper",
    "gentle": "whisper",
    "enunciated": "enunciated",
    "angry": "enunciated",
    "frustrated": "enunciated",
    "serious": "enunciated",
}


def map_mood_to_emotion(mood: str | None, language: str) -> str | None:
    """Map a persona mood tag to an Indic-Mio emotion tag for the given language."""
    if not mood:
        return None
    key = mood.strip().casefold()
    if not key:
        return None
    if language == "Tamil":
        return _MOOD_MAP_INDIC.get(key)
    return _MOOD_MAP_ENGLISH.get(key)


def select_vram_mode(
    mem_get_info: Callable[[], tuple[int, int]] | None = None,
) -> tuple[VRAMMode, int]:
    """Choose GPU precision based on free VRAM (E16).

    >= 1.6 GB free -> gpu_bf16
    >= 1.0 GB free -> gpu_int8
    else           -> unavailable
    Returns (mode, free_vram_mb).
    """
    if mem_get_info is None:
        try:
            import torch  # lazy import

            if not torch.cuda.is_available():
                return "unavailable", 0
            mem_get_info = torch.cuda.mem_get_info
        except Exception:
            return "unavailable", 0

    try:
        free_bytes, _total_bytes = mem_get_info()
    except Exception:
        return "unavailable", 0

    vram_mb = int(free_bytes // (1024 * 1024))
    if free_bytes >= BF16_MIN_FREE_BYTES:
        return "gpu_bf16", vram_mb
    if free_bytes >= INT8_MIN_FREE_BYTES:
        return "gpu_int8", vram_mb
    return "unavailable", vram_mb


@runtime_checkable
class TTSEngine(Protocol):
    """Protocol implemented by IndicMioEngine and FakeEngine."""

    mode: VRAMMode
    vram_mb: int
    voice_loaded: bool
    warm: bool

    def voices(self) -> list[str]:
        ...

    def warmup(self) -> None:
        ...

    def synthesize_stream(
        self,
        text: str,
        language: str = "English",
        emotion: str | None = None,
        voice: str = "lyra",
    ) -> Iterator[bytes]:
        ...


class FakeEngine:
    """Deterministic torch-free TTS engine for tests."""

    def __init__(
        self,
        *,
        mode: VRAMMode = "gpu_bf16",
        vram_mb: int = 2048,
        voices_list: list[str] | None = None,
        delay_s: float = 0.0,
    ) -> None:
        self.mode: VRAMMode = mode
        self.vram_mb = vram_mb
        self._voices = voices_list or ["lyra"]
        self.voice_loaded = mode != "unavailable"
        self.warm = False
        self.delay_s = delay_s
        self.calls: list[dict[str, str | None]] = []

    def voices(self) -> list[str]:
        return list(self._voices)

    def warmup(self) -> None:
        if self.mode != "unavailable":
            self.warm = True

    def synthesize_stream(
        self,
        text: str,
        language: str = "English",
        emotion: str | None = None,
        voice: str = "lyra",
    ) -> Iterator[bytes]:
        if self.mode == "unavailable":
            raise RuntimeError("TTS engine unavailable")
        self.calls.append(
            {"text": text, "language": language, "emotion": emotion, "voice": voice}
        )
        sr = 24000
        # Emit two 0.1s PCM16 chunks (4800 samples total = 9600 bytes)
        t = np.arange(int(0.1 * sr), dtype=np.float32) / sr
        pcm = (0.2 * np.sin(2.0 * np.pi * 440.0 * t) * 32767.0).astype(np.int16).tobytes()
        for _ in range(2):
            if self.delay_s > 0:
                time.sleep(self.delay_s)
            yield pcm


class IndicMioEngine:
    """Lazy-torch Indic-Mio LM + MioCodec engine with VRAM-aware precision."""

    SPEECH_OFFSET = 151669
    DECODE_EVERY = 16

    def __init__(
        self,
        *,
        lm_path: Path | str = "models/tts/indic-mio",
        codec_path: Path | str = "models/tts/miocodec",
        voice_path: Path | str = "config/voice/lyra.pt",
        mem_get_info: Callable[[], tuple[int, int]] | None = None,
    ) -> None:
        self.lm_path = Path(lm_path)
        self.codec_path = Path(codec_path)
        self.voice_path = Path(voice_path)
        self.mode, self.vram_mb = select_vram_mode(mem_get_info)
        self.voice_loaded = False
        self.warm = False
        self._lm = None
        self._tokenizer = None
        self._codec = None
        self._voice_emb = None

        if self.mode != "unavailable":
            self._load()

    def _load(self) -> None:
        import torch  # lazy import
        from transformers import AutoModelForCausalLM, AutoTokenizer

        dtype = torch.bfloat16
        self._tokenizer = AutoTokenizer.from_pretrained(str(self.lm_path))
        self._lm = AutoModelForCausalLM.from_pretrained(
            str(self.lm_path), torch_dtype=dtype, device_map="cuda"
        )
        if self.mode == "gpu_int8":
            from torchao.quantization import int8_weight_only, quantize_

            quantize_(self._lm, int8_weight_only())

        if self.voice_path.exists():
            self._voice_emb = torch.load(
                str(self.voice_path), map_location="cuda", weights_only=True
            )
            self.voice_loaded = True

    def voices(self) -> list[str]:
        return ["lyra"] if self.voice_loaded else []

    def warmup(self) -> None:
        if self.mode == "unavailable" or not self.voice_loaded:
            return
        self.warm = True

    def synthesize_stream(
        self,
        text: str,
        language: str = "English",
        emotion: str | None = None,
        voice: str = "lyra",
    ) -> Iterator[bytes]:
        if self.mode == "unavailable":
            raise RuntimeError("TTS engine unavailable (insufficient VRAM)")
        if self._lm is None or self._codec is None or self._voice_emb is None:
            raise RuntimeError("IndicMioEngine models/voice not loaded")
        # Streaming decode loop placeholder for real MioCodec integration
        raise NotImplementedError("IndicMioEngine.synthesize_stream requires MioCodec runtime")
