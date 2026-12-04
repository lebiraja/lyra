"""Tests for scripts/bench/dialog.py and fixture scripts."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.bench.dialog import (  # noqa: E402
    RUBRIC_KEYS,
    DialogTranscript,
    classify_lang,
    evaluate_dialog_set,
    load_dialog_scripts,
    save_dialog_result,
    script_ratio,
)
from scripts.bench.run import eval_g11  # noqa: E402

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "dialog"


class FakeBrain:
    """Deterministic bilingual fake brain for dialog tests."""

    def __init__(self, responses: dict[str, str]) -> None:
        self._responses = responses
        self.calls: list[list[dict[str, str]]] = []

    async def reply(self, messages: list[dict[str, str]]) -> str:
        self.calls.append(messages)
        last_user = messages[-1]["content"]
        return self._responses[last_user]


def test_script_ratio_and_classify_lang():
    assert classify_lang("Hello there, how are you?") == "en"
    assert classify_lang("காலை வணக்கம் நண்பா") == "ta"
    assert 0.1 < script_ratio("இன்னைக்கு morning standup late ஆச்சு") < 0.6
    assert classify_lang("இன்னைக்கு morning standup late ஆச்சு") == "mix"


@pytest.mark.asyncio
async def test_evaluate_dialog_set_with_fixtures_and_g11(tmp_path: Path):
    scripts = load_dialog_scripts(FIXTURES_DIR)
    assert len(scripts) == 3
    assert {s.lang for s in scripts} == {"en", "ta", "mix"}

    brain = FakeBrain(
        {
            "I've been staring at this memory leak for three hours.": "Three hours on one leak is rough. Want to step back for a bit?",
            "Yeah, I think I'll wrap up and look at it fresh tomorrow.": "Good call. Fresh eyes tomorrow will spot it faster.",
            "காலை வணக்கம், இன்னைக்கு ரொம்ப வேலை இருக்கு.": "காலை வணக்கம்! என்ன வேலை முதல்ல இருக்கு?",
            "முதல்ல report முடிக்கணும்.": "சரி, அமைதியா முடிச்சிடுங்க.",
            "இன்னைக்கு morning standup கொஞ்சம் late ஆச்சு, deployment issue.": "ஓ, deployment issue fix ஆச்சா இல்ல இன்னும் ஓடுதா?",
            "இப்போ fix பண்ணிட்டோம், relief ஆக இருக்கு.": "நல்லது, இப்போ take a break and relax பண்ணுங்க.",
        }
    )

    def fake_judge(transcript: DialogTranscript) -> dict[str, float]:
        assert len(transcript.turns) == 2
        return {k: 4.5 for k in RUBRIC_KEYS}

    result = await evaluate_dialog_set(scripts, brain, fake_judge, brain_name="fake-api")
    assert result.n_scripts == 3
    assert result.rubric_mean == 4.5
    assert result.lang_mirror_rate == 1.0
    assert result.passed is True

    out_file = save_dialog_result(result, tmp_path / "api_baseline.json")
    loaded = json.loads(out_file.read_text(encoding="utf-8"))
    g11_res = eval_g11({"rubric_mean": 4.2, "brain": "local_llama"}, loaded)
    assert g11_res.passed is True
