"""Import voice recordings and segment them into 3-15 s utterances (plan §20.1).

Pure stdlib at import time so host-side inspection or `--manifest-only` runs
never pull in ML dependencies. Silero VAD is imported lazily inside the
default VAD callable when segmentation runs inside the backend container.
"""

from __future__ import annotations

import argparse
import csv
import shutil
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

VadCallable = Callable[[Path], list[tuple[float, float]]]


@dataclass(frozen=True)
class ManifestRow:
    """One accepted source recording in eval/audio/manifest.csv."""

    file: str
    lang: str
    duration: float
    session: str


@dataclass(frozen=True)
class UttRow:
    """One segmented 3-15 s utterance in eval/audio/utts.csv."""

    utt_id: str
    file: str
    source_file: str
    lang: str
    session: str
    start_sec: float
    end_sec: float
    duration: float


def read_wav_info(path: Path) -> tuple[int, int, int, float]:
    """Return (sample_rate, n_channels, sample_width_bytes, duration_sec)."""
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        n_frames = wf.getnframes()
    duration = n_frames / float(sr) if sr > 0 else 0.0
    return sr, ch, sw, duration


def slice_wav(src: Path, dst: Path, start_sec: float, end_sec: float) -> float:
    """Slice [start_sec, end_sec] from src WAV into dst WAV; return actual duration."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(src), "rb") as wf:
        params = wf.getparams()
        sr = params.framerate
        start_frame = max(0, int(round(start_sec * sr)))
        end_frame = min(params.nframes, int(round(end_sec * sr)))
        n_frames = max(0, end_frame - start_frame)
        wf.setpos(start_frame)
        frames = wf.readframes(n_frames)

    with wave.open(str(dst), "wb") as out:
        out.setparams(params)
        out.writeframes(frames)

    return n_frames / float(sr) if sr > 0 else 0.0


def load_metadata(source_dir: Path) -> list[dict[str, str]]:
    """Load all metadata.csv rows under source_dir in deterministic order."""
    rows: list[dict[str, str]] = []
    for meta_path in sorted(source_dir.rglob("metadata.csv")):
        with meta_path.open("r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                normalized = {k.strip(): (v.strip() if v is not None else "") for k, v in row.items() if k}
                rows.append(normalized)
    return rows


def _row_filename(row: dict[str, str]) -> str:
    for key in ("filename", "file", "audio_file", "wav"):
        val = row.get(key, "")
        if val:
            return Path(val).name
    return ""


def _row_duration(row: dict[str, str]) -> float | None:
    for key in ("duration_sec", "duration"):
        val = row.get(key, "")
        if val:
            try:
                return float(val)
            except ValueError:
                return None
    return None


def match_label(
    wav_path: Path,
    actual_duration: float,
    metadata_rows: list[dict[str, str]],
    *,
    tolerance_s: float = 0.5,
) -> tuple[str, str] | None:
    """Apply plan §20.1 label rule: same filename and |duration_sec - actual| <= 0.5 s.

    Returns (lang, session) or None if unmatched / unknown.
    """
    best: tuple[float, str, str] | None = None
    for row in metadata_rows:
        if _row_filename(row) != wav_path.name:
            continue
        meta_dur = _row_duration(row)
        if meta_dur is None:
            continue
        diff = abs(meta_dur - actual_duration)
        if diff > tolerance_s:
            continue
        lang = row.get("lang") or row.get("language") or ""
        if not lang or lang.lower() == "unknown":
            continue
        session = row.get("session") or wav_path.parent.parent.name or "default"
        if best is None or diff < best[0]:
            best = (diff, lang, session)
    if best is None:
        return None
    return best[1], best[2]


def import_voice_clips(
    source_dir: Path,
    eval_audio_dir: Path,
    *,
    tolerance_s: float = 0.5,
) -> list[ManifestRow]:
    """Copy labelled WAVs from source_dir into eval_audio_dir/raw and write manifest.csv."""
    source_dir = source_dir.expanduser().resolve()
    raw_dir = eval_audio_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    metadata_rows = load_metadata(source_dir)
    wav_paths = sorted(source_dir.rglob("*.wav"))

    manifest: list[ManifestRow] = []
    seen_names: set[str] = set()
    for wav_path in wav_paths:
        if wav_path.name in seen_names:
            continue
        _, _, _, actual_dur = read_wav_info(wav_path)
        matched = match_label(wav_path, actual_dur, metadata_rows, tolerance_s=tolerance_s)
        if matched is None:
            continue
        lang, session = matched
        dst = raw_dir / wav_path.name
        if dst.exists():
            dst.chmod(0o644)
        shutil.copy2(wav_path, dst)
        seen_names.add(wav_path.name)
        manifest.append(
            ManifestRow(
                file=f"raw/{wav_path.name}",
                lang=lang,
                duration=round(actual_dur, 3),
                session=session,
            )
        )

    manifest.sort(key=lambda r: r.file)
    manifest_path = eval_audio_dir / "manifest.csv"
    with manifest_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["file", "lang", "duration", "session"])
        for row in manifest:
            writer.writerow([row.file, row.lang, f"{row.duration:.3f}", row.session])
    return manifest


def normalize_segments(
    segments: list[tuple[float, float]],
    total_duration: float,
    *,
    min_s: float = 3.0,
    max_s: float = 15.0,
    merge_gap_s: float = 0.4,
) -> list[tuple[float, float]]:
    """Merge short gaps, split segments > max_s, and filter to [min_s, max_s]."""
    clamped = sorted(
        (max(0.0, s), min(total_duration, e))
        for s, e in segments
        if min(total_duration, e) > max(0.0, s)
    )
    if not clamped:
        return []

    merged: list[list[float]] = [[clamped[0][0], clamped[0][1]]]
    for s, e in clamped[1:]:
        prev = merged[-1]
        if s - prev[1] <= merge_gap_s and (e - prev[0]) <= max_s:
            prev[1] = max(prev[1], e)
        else:
            merged.append([s, e])

    out: list[tuple[float, float]] = []
    for s, e in merged:
        cur = s
        while cur + max_s < e:
            out.append((round(cur, 3), round(cur + max_s, 3)))
            cur += max_s
        if (e - cur) >= (min_s - 1e-6):
            out.append((round(cur, 3), round(e, 3)))
    return out


def _silero_vad_segments(wav_path: Path) -> list[tuple[float, float]]:
    """Default Silero VAD segmenter (lazy ML imports, runs inside backend container)."""
    import torch  # noqa: PLC0415
    from silero_vad import get_speech_timestamps, load_silero_vad, read_audio  # noqa: PLC0415

    model = load_silero_vad()
    wav = read_audio(str(wav_path), sampling_rate=16000)
    with torch.no_grad():
        stamps = get_speech_timestamps(wav, model, sampling_rate=16000, return_seconds=True)
    return [(float(t["start"]), float(t["end"])) for t in stamps]


def segment_utterances(
    manifest: list[ManifestRow],
    eval_audio_dir: Path,
    vad_fn: VadCallable | None = None,
    *,
    min_s: float = 3.0,
    max_s: float = 15.0,
) -> list[UttRow]:
    """Segment manifest WAVs into 3-15 s utterances under eval_audio_dir/utts/."""
    vad = vad_fn or _silero_vad_segments
    utts_dir = eval_audio_dir / "utts"
    utts_dir.mkdir(parents=True, exist_ok=True)
    for stale in utts_dir.glob("*.wav"):
        stale.unlink()

    utts: list[UttRow] = []
    for row in sorted(manifest, key=lambda r: r.file):
        src_path = eval_audio_dir / row.file
        _, _, _, total_dur = read_wav_info(src_path)
        raw_segs = vad(src_path)
        segs = normalize_segments(raw_segs, total_dur, min_s=min_s, max_s=max_s)
        stem = src_path.stem
        for idx, (start_s, end_s) in enumerate(segs):
            utt_id = f"{stem}_utt_{idx:04d}"
            utt_rel = f"utts/{utt_id}.wav"
            actual_dur = slice_wav(src_path, eval_audio_dir / utt_rel, start_s, end_s)
            if actual_dur < min_s - 0.05:
                (eval_audio_dir / utt_rel).unlink(missing_ok=True)
                continue
            utts.append(
                UttRow(
                    utt_id=utt_id,
                    file=utt_rel,
                    source_file=row.file,
                    lang=row.lang,
                    session=row.session,
                    start_sec=round(start_s, 3),
                    end_sec=round(end_s, 3),
                    duration=round(actual_dur, 3),
                )
            )

    utts_csv = eval_audio_dir / "utts.csv"
    with utts_csv.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["utt_id", "file", "source_file", "lang", "session", "start_sec", "end_sec", "duration"])
        for u in utts:
            writer.writerow([
                u.utt_id,
                u.file,
                u.source_file,
                u.lang,
                u.session,
                f"{u.start_sec:.3f}",
                f"{u.end_sec:.3f}",
                f"{u.duration:.3f}",
            ])
    return utts


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Import and segment voice eval clips (plan §20.1).")
    p.add_argument("--source-dir", type=Path, default=Path("~/Projects/voice-auth"))
    p.add_argument("--dest-dir", type=Path, default=Path("eval/audio"))
    p.add_argument("--tolerance-s", type=float, default=0.5)
    p.add_argument("--min-s", type=float, default=3.0)
    p.add_argument("--max-s", type=float, default=15.0)
    p.add_argument("--manifest-only", action="store_true", help="Skip Silero VAD segmentation.")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    manifest = import_voice_clips(args.source_dir, args.dest_dir, tolerance_s=args.tolerance_s)
    print(f"manifest: {len(manifest)} clips -> {args.dest_dir / 'manifest.csv'}")
    if not args.manifest_only:
        utts = segment_utterances(manifest, args.dest_dir, min_s=args.min_s, max_s=args.max_s)
        print(f"utts: {len(utts)} segments -> {args.dest_dir / 'utts.csv'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
