"""Benchmark gate runner: `python -m scripts.bench.run <gate>` (plan §20, hybrid-poc §5-6).

Pure stdlib + pydantic + scripts.bench.metrics; no ML model imports.
Writes `docs/benchmarks/<gate>-<date>.md` and `.json`.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import re
import statistics
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from scripts.bench.metrics import cer, code_mix_fidelity, wer


class GateResult(BaseModel):
    """Structured result emitted by every gate subcommand."""

    gate: str
    date: str
    passed: bool
    metrics: dict[str, Any] = Field(default_factory=dict)
    thresholds: dict[str, Any] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)


def percentile(values: list[float], p: float) -> float:
    """Compute linear-interpolated percentile (0 <= p <= 100) on a non-empty list."""
    if not values:
        raise ValueError("Cannot compute percentile of empty list")
    s = sorted(values)
    if len(s) == 1:
        return s[0]
    k = (len(s) - 1) * (p / 100.0)
    f = int(k)
    c = min(f + 1, len(s) - 1)
    if f == c:
        return s[f]
    return s[f] + (k - f) * (s[c] - s[f])


# ---- G0h: VRAM + RAM budget ----


def parse_nvidia_smi_vram_mb(text: str) -> list[float]:
    """Parse MiB numbers from `nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits`."""
    vals: list[float] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        m = re.search(r"(\d+(?:\.\d+)?)", line)
        if m:
            vals.append(float(m.group(1)))
    return vals


def parse_free_ram_avail_mb(text: str) -> list[float]:
    """Parse available RAM in MiB from `free -m` output (Mem: row, last/available column)."""
    vals: list[float] = []
    for line in text.splitlines():
        if line.lstrip().startswith("Mem:"):
            parts = line.split()
            if len(parts) >= 7:
                vals.append(float(parts[6]))
            elif len(parts) >= 4:
                vals.append(float(parts[3]))
    return vals


def eval_g0h(
    vram_samples_mb: list[float],
    ram_avail_samples_mb: list[float],
    *,
    max_vram_gb: float = 4.6,
    min_ram_headroom_gb: float = 2.0,
    date_str: str | None = None,
) -> GateResult:
    """Evaluate G0h: peak VRAM <= 4.6 GB (GiB) and min RAM headroom >= 2.0 GB (GiB)."""
    if not vram_samples_mb:
        raise ValueError("vram_samples_mb must not be empty")
    if not ram_avail_samples_mb:
        raise ValueError("ram_avail_samples_mb must not be empty")

    peak_vram_mb = max(vram_samples_mb)
    peak_vram_gb = round(peak_vram_mb / 1024.0, 4)
    min_ram_mb = min(ram_avail_samples_mb)
    min_ram_gb = round(min_ram_mb / 1024.0, 4)
    passed = peak_vram_gb <= max_vram_gb and min_ram_gb >= min_ram_headroom_gb

    return GateResult(
        gate="g0h",
        date=date_str or dt.date.today().isoformat(),
        passed=passed,
        metrics={
            "peak_vram_mb": round(peak_vram_mb, 2),
            "peak_vram_gb": peak_vram_gb,
            "min_ram_headroom_mb": round(min_ram_mb, 2),
            "min_ram_headroom_gb": min_ram_gb,
            "n_vram_samples": len(vram_samples_mb),
            "n_ram_samples": len(ram_avail_samples_mb),
        },
        thresholds={
            "max_vram_gb": max_vram_gb,
            "min_ram_headroom_gb": min_ram_headroom_gb,
        },
    )


# ---- G2h: ASR accuracy (EN WER, TA CER, code-mix fidelity, LID) ----


def load_g2h_rows(refs_csv: Path, transcripts_csv: Path | None = None) -> list[dict[str, str]]:
    """Load refs.csv, optionally joining transcripts.csv on `utt_id`."""
    with refs_csv.open("r", encoding="utf-8", newline="") as f:
        refs = list(csv.DictReader(f))
    if transcripts_csv is None:
        return refs

    with transcripts_csv.open("r", encoding="utf-8", newline="") as f:
        hyps = {r["utt_id"]: r for r in csv.DictReader(f)}

    merged: list[dict[str, str]] = []
    for r in refs:
        uid = r["utt_id"]
        h = hyps.get(uid, {})
        merged.append({**r, **h})
    return merged


def eval_g2h(
    rows: list[dict[str, str]],
    *,
    max_en_wer: float = 0.10,
    max_ta_cer: float = 0.15,
    min_codemix_fidelity: float = 0.85,
    date_str: str | None = None,
) -> GateResult:
    """Evaluate G2h: EN WER <= 10%, TA CER <= 15%, code-mix fidelity >= 85%."""
    if not rows:
        raise ValueError("G2h input rows must not be empty")

    en_wers: list[float] = []
    ta_cers: list[float] = []
    mix_fids: list[float] = []
    lid_total = 0
    lid_correct = 0

    for row in rows:
        lang = row.get("lang", "").strip().lower()
        ref = row.get("ref", "")
        hyp = row.get("hyp", "")
        pred_lang = row.get("pred_lang", "").strip().lower()

        if pred_lang:
            lid_total += 1
            if pred_lang == lang:
                lid_correct += 1

        if lang == "en":
            en_wers.append(wer(ref, hyp))
        elif lang == "ta":
            ta_cers.append(cer(ref, hyp))
        elif lang in ("mix", "tanglish"):
            mix_fids.append(code_mix_fidelity(ref, hyp))

    en_wer_val = round(statistics.mean(en_wers), 4) if en_wers else None
    ta_cer_val = round(statistics.mean(ta_cers), 4) if ta_cers else None
    mix_fid_val = round(statistics.mean(mix_fids), 4) if mix_fids else None
    lid_acc_val = round(lid_correct / lid_total, 4) if lid_total > 0 else None

    checks: list[bool] = []
    if en_wer_val is not None:
        checks.append(en_wer_val <= max_en_wer)
    if ta_cer_val is not None:
        checks.append(ta_cer_val <= max_ta_cer)
    if mix_fid_val is not None:
        checks.append(mix_fid_val >= min_codemix_fidelity)
    passed = bool(checks) and all(checks)

    return GateResult(
        gate="g2h",
        date=date_str or dt.date.today().isoformat(),
        passed=passed,
        metrics={
            "en_wer": en_wer_val,
            "ta_cer": ta_cer_val,
            "code_mix_fidelity": mix_fid_val,
            "lid_accuracy": lid_acc_val,
            "counts": {"en": len(en_wers), "ta": len(ta_cers), "mix": len(mix_fids), "lid": lid_total},
        },
        thresholds={
            "max_en_wer": max_en_wer,
            "max_ta_cer": max_ta_cer,
            "min_codemix_fidelity": min_codemix_fidelity,
        },
    )


# ---- G5: Turn-end detection ----


def eval_g5(
    rows: list[dict[str, Any]],
    *,
    max_premature_cutoff_rate: float = 0.05,
    max_median_latency_ms: float = 300.0,
    date_str: str | None = None,
) -> GateResult:
    """Evaluate G5: premature cut-off rate <= 5%, median decision latency <= 300 ms."""
    if not rows:
        raise ValueError("G5 input rows must not be empty")

    incomplete_total = 0
    premature_cutoffs = 0
    latencies_ms: list[float] = []

    for row in rows:
        expected = str(row["expected"]).strip().lower()
        predicted = str(row["predicted"]).strip().lower()
        latencies_ms.append(float(row["latency_ms"]))
        if expected == "incomplete":
            incomplete_total += 1
            if predicted == "complete":
                premature_cutoffs += 1

    cutoff_rate = round(premature_cutoffs / incomplete_total, 4) if incomplete_total > 0 else 0.0
    median_lat = round(statistics.median(latencies_ms), 2)
    passed = cutoff_rate <= max_premature_cutoff_rate and median_lat <= max_median_latency_ms

    return GateResult(
        gate="g5",
        date=date_str or dt.date.today().isoformat(),
        passed=passed,
        metrics={
            "premature_cutoff_rate": cutoff_rate,
            "premature_cutoffs": premature_cutoffs,
            "incomplete_total": incomplete_total,
            "median_decision_ms": median_lat,
            "total_turns": len(rows),
        },
        thresholds={
            "max_premature_cutoff_rate": max_premature_cutoff_rate,
            "max_median_latency_ms": max_median_latency_ms,
        },
    )


# ---- S1: End-of-speech to first-audio latency ----


def eval_s1(
    latencies_ms: list[float],
    *,
    target: Literal["poc", "local"] = "poc",
    date_str: str | None = None,
) -> GateResult:
    """Evaluate S1: median/p90 first-audio latency vs POC (1.8s / 2.8s) or local (1.0s / 1.5s)."""
    if not latencies_ms:
        raise ValueError("S1 latencies_ms must not be empty")

    max_med_s, max_p90_s = (1.8, 2.8) if target == "poc" else (1.0, 1.5)
    med_s = round(statistics.median(latencies_ms) / 1000.0, 4)
    p90_s = round(percentile(latencies_ms, 90.0) / 1000.0, 4)
    passed = med_s <= max_med_s and p90_s <= max_p90_s

    return GateResult(
        gate="s1",
        date=date_str or dt.date.today().isoformat(),
        passed=passed,
        metrics={
            "target": target,
            "median_s": med_s,
            "p90_s": p90_s,
            "n_turns": len(latencies_ms),
        },
        thresholds={
            "max_median_s": max_med_s,
            "max_p90_s": max_p90_s,
        },
    )


# ---- G11: Swap parity ----


def eval_g11(
    candidate: dict[str, Any],
    baseline: dict[str, Any],
    *,
    min_parity_ratio: float = 0.90,
    date_str: str | None = None,
) -> GateResult:
    """Evaluate G11: candidate dialog rubric mean >= 90% of baseline rubric mean."""
    cand_mean = float(candidate["rubric_mean"])
    base_mean = float(baseline["rubric_mean"])
    if base_mean <= 0:
        raise ValueError("baseline rubric_mean must be > 0")

    ratio = round(cand_mean / base_mean, 4)
    passed = ratio >= min_parity_ratio

    return GateResult(
        gate="g11",
        date=date_str or dt.date.today().isoformat(),
        passed=passed,
        metrics={
            "candidate_mean": round(cand_mean, 4),
            "baseline_mean": round(base_mean, 4),
            "parity_ratio": ratio,
            "candidate_brain": candidate.get("brain", "local"),
            "baseline_brain": baseline.get("brain", "api"),
        },
        thresholds={"min_parity_ratio": min_parity_ratio},
    )


# ---- Report rendering & CLI ----


def format_markdown(result: GateResult) -> str:
    """Render a GateResult into a concise Markdown report."""
    status = "PASS" if result.passed else "FAIL"
    lines = [
        f"# Gate {result.gate.upper()} — {status} ({result.date})",
        "",
        "## Metrics",
        "",
    ]
    for k, v in result.metrics.items():
        lines.append(f"- **{k}**: `{v}`")
    lines.extend(["", "## Thresholds", ""])
    for k, v in result.thresholds.items():
        lines.append(f"- **{k}**: `{v}`")
    if result.notes:
        lines.extend(["", "## Notes", ""])
        for note in result.notes:
            lines.append(f"- {note}")
    lines.append("")
    return "\n".join(lines)


def write_report(result: GateResult, out_dir: Path) -> tuple[Path, Path]:
    """Write `<gate>-<date>.json` and `<gate>-<date>.md` to out_dir."""
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{result.gate}-{result.date}"
    json_path = out_dir / f"{stem}.json"
    md_path = out_dir / f"{stem}.md"
    json_path.write_text(result.model_dump_json(indent=2) + "\n", encoding="utf-8")
    md_path.write_text(format_markdown(result), encoding="utf-8")
    return md_path, json_path


def _extract_g0h_samples(args: argparse.Namespace) -> tuple[list[float], list[float]]:
    if args.input:
        data = json.loads(args.input.read_text(encoding="utf-8"))
        if "vram_samples_mb" in data and "ram_avail_samples_mb" in data:
            return [float(x) for x in data["vram_samples_mb"]], [float(x) for x in data["ram_avail_samples_mb"]]
        samples = data.get("samples", [])
        return [float(s["vram_mb"]) for s in samples], [float(s["ram_avail_mb"]) for s in samples]
    vram = parse_nvidia_smi_vram_mb(args.nvidia_smi_log.read_text(encoding="utf-8"))
    ram = parse_free_ram_avail_mb(args.free_log.read_text(encoding="utf-8"))
    return vram, ram


def _extract_s1_latencies(path: Path) -> list[float]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if "latencies_ms" in data:
        return [float(x) for x in data["latencies_ms"]]
    turns = data.get("turns", [])
    return [float(t["first_audio_ms"]) for t in turns if t.get("first_audio_ms") is not None]


def _load_g5_rows(path: Path) -> list[dict[str, Any]]:
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else data["turns"]
    with path.open("r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m scripts.bench.run", description="Lyra v4 benchmark gate runner.")
    p.add_argument("--out-dir", type=Path, default=Path("docs/benchmarks"))
    p.add_argument("--date", default=None, help="YYYY-MM-DD override (default: today).")

    sub = p.add_subparsers(dest="gate", required=True)

    p_g0h = sub.add_parser("g0h", help="VRAM and RAM budget gate.")
    p_g0h.add_argument("--input", type=Path, help="Soak/sample JSON with vram_samples_mb and ram_avail_samples_mb.")
    p_g0h.add_argument("--nvidia-smi-log", type=Path, help="Raw nvidia-smi memory.used log.")
    p_g0h.add_argument("--free-log", type=Path, help="Raw `free -m` log.")

    p_g2h = sub.add_parser("g2h", help="ASR accuracy gate (WER, CER, code-mix fidelity).")
    p_g2h.add_argument("--refs", type=Path, required=True, help="Path to refs.csv.")
    p_g2h.add_argument("--transcripts", type=Path, default=None, help="Optional transcripts.csv joined on utt_id.")

    p_g5 = sub.add_parser("g5", help="Turn-end detection gate.")
    p_g5.add_argument("--input", type=Path, required=True, help="CSV or JSON of turn predictions.")

    p_s1 = sub.add_parser("s1", help="End-of-speech to first-audio latency gate.")
    p_s1.add_argument("--input", type=Path, required=True, help="Soak/trace JSON with turns[].first_audio_ms.")
    p_s1.add_argument("--target", choices=("poc", "local"), default="poc")

    p_g11 = sub.add_parser("g11", help="Swap parity gate (local vs API baseline).")
    p_g11.add_argument("--candidate", type=Path, required=True, help="Candidate dialog rubric result JSON.")
    p_g11.add_argument("--baseline", type=Path, required=True, help="Baseline API dialog rubric result JSON.")

    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    date_str = args.date or dt.date.today().isoformat()

    if args.gate == "g0h":
        vram, ram = _extract_g0h_samples(args)
        result = eval_g0h(vram, ram, date_str=date_str)
    elif args.gate == "g2h":
        rows = load_g2h_rows(args.refs, args.transcripts)
        result = eval_g2h(rows, date_str=date_str)
    elif args.gate == "g5":
        rows = _load_g5_rows(args.input)
        result = eval_g5(rows, date_str=date_str)
    elif args.gate == "s1":
        latencies = _extract_s1_latencies(args.input)
        result = eval_s1(latencies, target=args.target, date_str=date_str)
    elif args.gate == "g11":
        cand = json.loads(args.candidate.read_text(encoding="utf-8"))
        base = json.loads(args.baseline.read_text(encoding="utf-8"))
        result = eval_g11(cand, base, date_str=date_str)
    else:
        raise ValueError(f"Unknown gate: {args.gate}")

    md_path, json_path = write_report(result, args.out_dir)
    status = "PASS" if result.passed else "FAIL"
    print(f"[{status}] {result.gate}: {md_path} ({json_path})")
    return 0 if result.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
