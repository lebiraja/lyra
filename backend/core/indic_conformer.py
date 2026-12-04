"""IndicConformer ASR engine protocol and lazy sherpa-onnx implementation."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol, runtime_checkable

import numpy as np


@runtime_checkable
class IndicConformerEngine(Protocol):
    """Protocol for Tamil/multilingual IndicConformer ASR engines."""

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        """Blocking transcription of float32 mono audio; call in an executor."""
        ...


class SherpaIndicConformer:
    """Lazy sherpa-onnx wrapper for ai4bharat/indic-conformer-600m-multilingual.

    `sherpa_onnx` is imported inside `__init__` so this module can be imported
    without sherpa-onnx installed (e.g. in unit tests).
    """

    def __init__(
        self,
        model_dir: Path | str,
        *,
        num_threads: int = 2,
        provider: str = "cpu",
    ) -> None:
        import sherpa_onnx  # lazy import: optional heavy dependency

        root = Path(model_dir)
        model_path = self._pick_model_file(root)
        tokens_path = root / "tokens.txt"
        if not tokens_path.exists():
            raise FileNotFoundError(f"Missing tokens.txt in {root}")

        self._recognizer = sherpa_onnx.OfflineRecognizer.from_nemo_ctc(
            model=str(model_path),
            tokens=str(tokens_path),
            num_threads=num_threads,
            provider=provider,
        )

    @staticmethod
    def _pick_model_file(root: Path) -> Path:
        for name in ("model.int8.onnx", "model.onnx"):
            candidate = root / name
            if candidate.exists():
                return candidate
        raise FileNotFoundError(f"No ONNX model found in {root}")

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        """Transcribe float32 mono audio using sherpa-onnx OfflineRecognizer."""
        if audio.size == 0:
            return ""
        samples = audio.astype(np.float32, copy=False)
        stream = self._recognizer.create_stream()
        stream.accept_waveform(sample_rate, samples)
        self._recognizer.decode_stream(stream)
        return (stream.result.text or "").strip()
