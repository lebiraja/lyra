"""Tests for backend.core.pcm.PcmValidator."""

import numpy as np

from backend.core.pcm import PcmValidator


def _sine_pcm16(duration_s: float, amp: float = 0.25, sr: int = 24000) -> bytes:
    t = np.arange(int(duration_s * sr), dtype=np.float32) / sr
    wave = (amp * np.sin(2.0 * np.pi * 440.0 * t) * 32767.0).astype(np.int16)
    return wave.tobytes()


def test_valid_pcm_chunk():
    v = PcmValidator()
    # "Hello world" = 11 chars -> [0.132s, 2.64s]
    res = v.validate(_sine_pcm16(0.5), "Hello world", first_chunk_latency_s=0.3)
    assert res.valid is True
    assert res.reason is None
    assert res.rms_dbfs is not None and res.rms_dbfs > -50.0


def test_rejects_nan_and_inf():
    v = PcmValidator()
    arr_nan = np.full(12000, np.nan, dtype=np.float32)
    assert v.validate(arr_nan, "Hello world").reason == "nan_or_inf"

    arr_inf = np.full(12000, np.inf, dtype=np.float32)
    assert v.validate(arr_inf, "Hello world").reason == "nan_or_inf"


def test_rejects_rms_below_floor():
    v = PcmValidator()
    silent = b"\x00\x00" * 12000
    res = v.validate(silent, "Hello world")
    assert res.valid is False
    assert res.reason == "rms_below_floor"


def test_rejects_duration_out_of_bounds():
    v = PcmValidator()
    # Too short for 20 chars (min = 20 * 0.012 = 0.24s)
    res_short = v.validate(_sine_pcm16(0.05), "Twenty chars string!")
    assert res_short.valid is False
    assert res_short.reason == "duration_out_of_bounds"

    # Too long for 4 chars (max = 4 * 0.24 = 0.96s)
    res_long = v.validate(_sine_pcm16(2.0), "Okay")
    assert res_long.valid is False
    assert res_long.reason == "duration_out_of_bounds"


def test_rejects_first_chunk_timeout():
    v = PcmValidator(first_chunk_timeout_s=1.5)
    res = v.validate(_sine_pcm16(0.5), "Hello world", first_chunk_latency_s=1.6)
    assert res.valid is False
    assert res.reason == "first_chunk_timeout"
