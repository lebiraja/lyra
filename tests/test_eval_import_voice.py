"""Tests for scripts/eval_import_voice.py using synthetic WAVs in tmp_path."""

from __future__ import annotations

import csv
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.eval_import_voice import (  # noqa: E402
    import_voice_clips,
    normalize_segments,
    read_wav_info,
    segment_utterances,
)


def _write_silence_wav(path: Path, duration_s: float, sample_rate: int = 16000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    n_frames = int(round(duration_s * sample_rate))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * n_frames)


def _write_metadata(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["filename", "duration_sec", "lang", "session"])
        writer.writeheader()
        writer.writerows(rows)


def test_import_voice_clips_duration_match_and_unknown_exclusion(tmp_path: Path):
    src = tmp_path / "voice_auth"
    dest = tmp_path / "eval" / "audio"

    _write_silence_wav(src / "data/raw/lebi/lebi/s1/audio/clip_en.wav", 4.0)
    _write_silence_wav(src / "data/raw/lebi/lebi/s1/audio/clip_ta.wav", 6.2)
    _write_silence_wav(src / "data/raw/lebi/lebi/s1/audio/clip_mismatch.wav", 10.0)
    _write_silence_wav(src / "data/raw/lebi/lebi/s1/audio/clip_unlisted.wav", 5.0)
    _write_silence_wav(src / "data/raw/lebi/lebi/s1/audio/clip_unknown.wav", 5.0)

    _write_metadata(
        src / "data/raw/lebi/lebi/s1/metadata.csv",
        [
            {"filename": "clip_en.wav", "duration_sec": "4.2", "lang": "en", "session": "s1"},
            {"filename": "clip_ta.wav", "duration_sec": "6.0", "lang": "ta", "session": "s1"},
            {"filename": "clip_mismatch.wav", "duration_sec": "8.0", "lang": "en", "session": "s1"},
            {"filename": "clip_unknown.wav", "duration_sec": "5.0", "lang": "unknown", "session": "s1"},
        ],
    )

    manifest = import_voice_clips(src, dest)
    assert [m.file for m in manifest] == ["raw/clip_en.wav", "raw/clip_ta.wav"]
    assert [m.lang for m in manifest] == ["en", "ta"]
    assert (dest / "raw" / "clip_en.wav").exists()
    assert not (dest / "raw" / "clip_mismatch.wav").exists()
    assert not (dest / "raw" / "clip_unlisted.wav").exists()
    assert not (dest / "raw" / "clip_unknown.wav").exists()

    # Idempotent re-run produces identical manifest.csv
    first_csv = (dest / "manifest.csv").read_text(encoding="utf-8")
    manifest2 = import_voice_clips(src, dest)
    assert manifest2 == manifest
    assert (dest / "manifest.csv").read_text(encoding="utf-8") == first_csv


def test_normalize_segments_bounds():
    segs = normalize_segments(
        [(0.2, 1.0), (1.2, 4.5), (6.0, 25.0), (26.0, 27.0)],
        total_duration=30.0,
        min_s=3.0,
        max_s=15.0,
    )
    # (0.2, 1.0) + (1.2, 4.5) merge to (0.2, 4.5) -> 4.3s
    # (6.0, 25.0) splits to (6.0, 21.0) [15s] and (21.0, 25.0) [4s]
    # (26.0, 27.0) is 1s < 3s -> dropped
    assert segs == [(0.2, 4.5), (6.0, 21.0), (21.0, 25.0)]


def test_segment_utterances_deterministic_and_idempotent(tmp_path: Path):
    src = tmp_path / "voice_auth"
    dest = tmp_path / "eval" / "audio"
    _write_silence_wav(src / "s1/audio/a.wav", 20.0)
    _write_metadata(
        src / "s1/metadata.csv",
        [{"filename": "a.wav", "duration_sec": "20.0", "lang": "mix", "session": "s1"}],
    )
    manifest = import_voice_clips(src, dest)

    def fake_vad(_wav_path: Path) -> list[tuple[float, float]]:
        return [(0.5, 5.0), (6.0, 14.0), (15.0, 16.5)]

    utts1 = segment_utterances(manifest, dest, vad_fn=fake_vad)
    assert len(utts1) == 2
    assert all(3.0 <= u.duration <= 15.0 for u in utts1)
    for u in utts1:
        _, _, _, dur = read_wav_info(dest / u.file)
        assert abs(dur - u.duration) < 0.01

    csv_first = (dest / "utts.csv").read_text(encoding="utf-8")
    utts2 = segment_utterances(manifest, dest, vad_fn=fake_vad)
    assert utts2 == utts1
    assert (dest / "utts.csv").read_text(encoding="utf-8") == csv_first
