"""Tests for scripts/bench/run.py gates (g0h, g2h, g5, s1, g11)."""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.bench.run import (  # noqa: E402
    eval_g0h,
    eval_g2h,
    eval_g5,
    eval_g11,
    eval_s1,
    main,
    parse_free_ram_avail_mb,
    parse_nvidia_smi_vram_mb,
)


def test_g0h_pass_and_fail_and_raw_parsers(tmp_path: Path):
    smi = "2048\n4096\n4500\n"
    free = (
        "               total        used        free      shared  buff/cache   available\n"
        "Mem:           15800        9000        2000         300        4800        6800\n"
        "Mem:           15800       12000        1000         300        2800        3800\n"
    )
    vram = parse_nvidia_smi_vram_mb(smi)
    ram = parse_free_ram_avail_mb(free)
    assert vram == [2048.0, 4096.0, 4500.0]
    assert ram == [6800.0, 3800.0]

    res = eval_g0h(vram, ram, date_str="2026-12-05")
    assert res.passed is True
    assert res.metrics["peak_vram_gb"] == round(4500.0 / 1024.0, 4)

    res_fail = eval_g0h([4900.0], [3000.0], date_str="2026-12-05")
    assert res_fail.passed is False

    # CLI test with JSON input
    in_json = tmp_path / "soak.json"
    in_json.write_text(json.dumps({"vram_samples_mb": [4000.0], "ram_avail_samples_mb": [4096.0]}))
    out_dir = tmp_path / "bench"
    rc = main(["--out-dir", str(out_dir), "--date", "2026-12-05", "g0h", "--input", str(in_json)])
    assert rc == 0
    assert (out_dir / "g0h-2026-12-05.md").exists()
    assert (out_dir / "g0h-2026-12-05.json").exists()


def test_g2h_metrics_and_thresholds(tmp_path: Path):
    rows = [
        {"utt_id": "u1", "lang": "en", "pred_lang": "en", "ref": "hello world", "hyp": "hello world"},
        {"utt_id": "u2", "lang": "ta", "pred_lang": "ta", "ref": "வணக்கம்", "hyp": "வணக்கம்"},
        {"utt_id": "u3", "lang": "mix", "pred_lang": "mix", "ref": "நான் meeting க்கு late", "hyp": "நான் meeting க்கு late"},
    ]
    res = eval_g2h(rows, date_str="2026-12-05")
    assert res.passed is True
    assert res.metrics["en_wer"] == 0.0
    assert res.metrics["ta_cer"] == 0.0
    assert res.metrics["code_mix_fidelity"] == 1.0
    assert res.metrics["lid_accuracy"] == 1.0

    # CLI with refs.csv + transcripts.csv
    refs = tmp_path / "refs.csv"
    hyps = tmp_path / "hyps.csv"
    with refs.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["utt_id", "lang", "ref"])
        w.writeheader()
        w.writerow({"utt_id": "u1", "lang": "en", "ref": "one two three"})
    with hyps.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["utt_id", "pred_lang", "hyp"])
        w.writeheader()
        w.writerow({"utt_id": "u1", "pred_lang": "en", "hyp": "four five six"})

    rc = main(["--out-dir", str(tmp_path / "out"), "--date", "2026-12-05", "g2h", "--refs", str(refs), "--transcripts", str(hyps)])
    assert rc == 1


def test_g5_turn_end_gate():
    rows = [
        {"id": "1", "expected": "incomplete", "predicted": "incomplete", "latency_ms": 120},
        {"id": "2", "expected": "incomplete", "predicted": "incomplete", "latency_ms": 180},
        {"id": "3", "expected": "complete", "predicted": "complete", "latency_ms": 200},
    ]
    assert eval_g5(rows).passed is True

    bad_rows = [
        {"id": "1", "expected": "incomplete", "predicted": "complete", "latency_ms": 120},
        {"id": "2", "expected": "complete", "predicted": "complete", "latency_ms": 150},
    ]
    res_fail = eval_g5(bad_rows)
    assert res_fail.passed is False
    assert res_fail.metrics["premature_cutoff_rate"] == 1.0


def test_s1_poc_and_local_targets(tmp_path: Path):
    lats = [900.0, 1100.0, 1200.0, 1400.0, 2000.0]
    res_poc = eval_s1(lats, target="poc")
    assert res_poc.passed is True

    res_local = eval_s1(lats, target="local")
    assert res_local.passed is False

    soak_json = tmp_path / "soak.json"
    soak_json.write_text(json.dumps({"turns": [{"first_audio_ms": x} for x in lats]}))
    rc = main(["--out-dir", str(tmp_path / "out"), "--date", "2026-12-05", "s1", "--input", str(soak_json)])
    assert rc == 0


def test_g11_swap_parity(tmp_path: Path):
    assert eval_g11({"rubric_mean": 3.6}, {"rubric_mean": 4.0}).passed is True
    assert eval_g11({"rubric_mean": 3.5}, {"rubric_mean": 4.0}).passed is False

    cand = tmp_path / "cand.json"
    base = tmp_path / "base.json"
    cand.write_text(json.dumps({"rubric_mean": 3.8, "brain": "local_llama"}))
    base.write_text(json.dumps({"rubric_mean": 4.0, "brain": "anthropic"}))
    rc = main(["--out-dir", str(tmp_path / "out"), "--date", "2026-12-05", "g11", "--candidate", str(cand), "--baseline", str(base)])
    assert rc == 0
