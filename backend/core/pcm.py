"""PCM audio validation for TTS output (plan §9.3)."""

from __future__ import annotations

import math

import numpy as np
from pydantic import BaseModel

DEFAULT_SAMPLE_RATE = 24000


class PcmValidationResult(BaseModel):
    """Outcome of validating a synthesized PCM chunk."""

    valid: bool
    reason: str | None = None
    rms_dbfs: float | None = None
    duration_s: float = 0.0


class PcmValidator:
    """Validates synthesized PCM chunks before sending to the client (plan §9.3).

    Rejects a chunk when any of these hold:
    - empty or misaligned PCM16 byte length
    - NaN or Inf present (float input)
    - RMS < -50 dBFS over the whole chunk
    - duration outside [0.04 s/char * 0.3, 0.12 s/char * 2] of text length
    - first-chunk latency > 1.5 s (configurable)
    """

    def __init__(
        self,
        *,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        rms_floor_dbfs: float = -50.0,
        min_s_per_char: float = 0.04 * 0.3,
        max_s_per_char: float = 0.12 * 2.0,
        first_chunk_timeout_s: float = 1.5,
    ) -> None:
        self.sample_rate = sample_rate
        self.rms_floor_dbfs = rms_floor_dbfs
        self.min_s_per_char = min_s_per_char
        self.max_s_per_char = max_s_per_char
        self.first_chunk_timeout_s = first_chunk_timeout_s

    def validate(
        self,
        pcm: bytes | np.ndarray,
        text: str,
        *,
        first_chunk_latency_s: float | None = None,
    ) -> PcmValidationResult:
        if first_chunk_latency_s is not None and first_chunk_latency_s > self.first_chunk_timeout_s:
            return PcmValidationResult(
                valid=False,
                reason="first_chunk_timeout",
            )

        if isinstance(pcm, (bytes, bytearray, memoryview)):
            raw = bytes(pcm)
            if len(raw) == 0:
                return PcmValidationResult(valid=False, reason="empty_pcm")
            if len(raw) % 2 != 0:
                return PcmValidationResult(valid=False, reason="misaligned_pcm16")
            samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        else:
            samples = np.asarray(pcm, dtype=np.float32).reshape(-1)
            if samples.size == 0:
                return PcmValidationResult(valid=False, reason="empty_pcm")
            if not np.isfinite(samples).all():
                return PcmValidationResult(valid=False, reason="nan_or_inf")

        duration_s = float(samples.size) / float(self.sample_rate)

        rms = float(np.sqrt(np.mean(np.square(samples))))
        if rms <= 0.0:
            rms_dbfs = -math.inf
        else:
            rms_dbfs = 20.0 * math.log10(rms)

        if rms_dbfs < self.rms_floor_dbfs:
            return PcmValidationResult(
                valid=False,
                reason="rms_below_floor",
                rms_dbfs=rms_dbfs if math.isfinite(rms_dbfs) else -120.0,
                duration_s=duration_s,
            )

        n_chars = max(1, len(text.strip()))
        min_dur = n_chars * self.min_s_per_char
        max_dur = n_chars * self.max_s_per_char
        if duration_s < min_dur or duration_s > max_dur:
            return PcmValidationResult(
                valid=False,
                reason="duration_out_of_bounds",
                rms_dbfs=rms_dbfs,
                duration_s=duration_s,
            )

        return PcmValidationResult(
            valid=True,
            reason=None,
            rms_dbfs=rms_dbfs,
            duration_s=duration_s,
        )
