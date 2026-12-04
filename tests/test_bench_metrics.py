import os
import stat
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.bench.metrics import cer, code_mix_fidelity, normalize, wer  # noqa: E402


def test_normalize_strips_zwj_danda_and_nfc():
    assert normalize("வணக்கம்‍।  Hello!") == "வணக்கம் hello"


def test_wer_basic():
    assert wer("the cat sat", "the cat sat") == 0
    assert round(wer("the cat sat", "the bat sat"), 3) == round(1 / 3, 3)


def test_cer_ignores_punctuation_and_case():
    assert cer("Hello, World!", "hello world") == 0


def test_code_mix_fidelity():
    ref = "நான் meeting க்கு late ஆகிட்டேன்"
    assert code_mix_fidelity(ref, "நான் meeting க்கு late ஆகிட்டேன்") == 1.0
    assert code_mix_fidelity(ref, "நான் கூட்டத்துக்கு தாமதம் ஆகிட்டேன்") == 0.0


def _run_preflight(tmp_path: Path, smi_out: str, apps_out: str, **env):
    shim = tmp_path / "nvidia-smi"
    shim.write_text(
        "#!/bin/sh\n"
        'case "$*" in *memory.free*) printf "%s\\n" "' + smi_out + '";;\n'
        '*compute-apps*) printf "%s\\n" "' + apps_out + '";; esac\n'
    )
    shim.chmod(shim.stat().st_mode | stat.S_IEXEC)
    script = Path(__file__).resolve().parent.parent / "scripts" / "preflight.sh"
    return subprocess.run(
        ["bash", str(script)], capture_output=True, text=True,
        env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", **env},
    )


def test_preflight_ok(tmp_path):
    r = _run_preflight(tmp_path, "5200", "")
    assert r.returncode == 0 and "preflight ok" in r.stdout


def test_preflight_refuses_foreign_process(tmp_path):
    r = _run_preflight(tmp_path, "5200", "123, firefox, 900")
    assert r.returncode == 1 and "firefox" in r.stderr


def test_preflight_force_overrides(tmp_path):
    r = _run_preflight(tmp_path, "1000", "123, firefox, 900", FORCE="1")
    assert r.returncode == 0
