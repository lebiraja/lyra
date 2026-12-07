"""Dialog-set + rubric runner (plan §8, §20.1, persona.md §8).

Loads `eval/dialog/*.yaml`, drives any BrainClient-like object with
`async reply(messages) -> str`, checks language mirroring via plan §8 script
ratios, scores with an injected judge callable, and writes a JSON report
compatible with `scripts/bench/run.py g11`.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import statistics
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal, Protocol

import yaml
from pydantic import BaseModel, Field

RUBRIC_KEYS: tuple[str, ...] = (
    "warmth",
    "naturalness",
    "curiosity",
    "specificity",
    "no_sycophancy",
    "language_mirror",
)

_TAMIL_RE = re.compile(r"[\u0B80-\u0BFF]")
_LATIN_RE = re.compile(r"[A-Za-z]")


class BrainLike(Protocol):
    """Minimal BrainClient adapter contract."""

    async def reply(self, messages: list[dict[str, str]]) -> str: ...


JudgeCallable = Callable[["DialogTranscript"], dict[str, float] | Awaitable[dict[str, float]]]


class DialogTurn(BaseModel):
    user: str
    expected_lang: Literal["en", "ta", "mix"] | None = None
    rubric_notes: str = ""


class DialogScript(BaseModel):
    id: str
    lang: Literal["en", "ta", "mix"]
    title: str = ""
    system_hint: str = ""
    turns: list[DialogTurn]


class TurnRecord(BaseModel):
    user: str
    assistant: str
    expected_lang: Literal["en", "ta", "mix"]
    detected_lang: Literal["en", "ta", "mix"]
    script_ratio: float
    lang_mirror_match: bool


class DialogTranscript(BaseModel):
    script_id: str
    lang: Literal["en", "ta", "mix"]
    title: str = ""
    turns: list[TurnRecord]


class ScriptScore(BaseModel):
    script_id: str
    lang: Literal["en", "ta", "mix"]
    scores: dict[str, float]
    mean_score: float
    lang_mirror_rate: float
    turns: list[TurnRecord]


class DialogResult(BaseModel):
    brain: str
    n_scripts: int
    rubric_mean: float
    rubric_items: dict[str, float]
    lang_mirror_rate: float
    passed: bool
    scripts: list[ScriptScore] = Field(default_factory=list)


def script_ratio(text: str) -> float:
    """Plan §8: r = ta / (ta + la), where ta = U+0B80..U+0BFF and la = [A-Za-z]."""
    ta = len(_TAMIL_RE.findall(text))
    la = len(_LATIN_RE.findall(text))
    total = ta + la
    if total == 0:
        return 0.0
    return ta / total


def classify_lang(text: str) -> Literal["en", "ta", "mix"]:
    """Plan §8: r >= 0.6 -> ta, r <= 0.1 -> en, else mix."""
    r = script_ratio(text)
    if r >= 0.6:
        return "ta"
    if r <= 0.1:
        return "en"
    return "mix"


def load_dialog_scripts(dialog_dir: Path) -> list[DialogScript]:
    """Load and validate all *.yaml / *.yml scripts in dialog_dir."""
    paths = sorted(list(dialog_dir.glob("*.yaml")) + list(dialog_dir.glob("*.yml")))
    scripts: list[DialogScript] = []
    for p in paths:
        raw = yaml.safe_load(p.read_text(encoding="utf-8"))
        scripts.append(DialogScript.model_validate(raw))
    return scripts


async def run_script(
    script: DialogScript,
    brain: BrainLike,
    judge: JudgeCallable,
) -> ScriptScore:
    """Run one dialog script against brain, check language mirroring, and score with judge."""
    messages: list[dict[str, str]] = []
    if script.system_hint:
        messages.append({"role": "system", "content": script.system_hint})

    records: list[TurnRecord] = []
    for turn in script.turns:
        messages.append({"role": "user", "content": turn.user})
        reply_text = await brain.reply(list(messages))
        messages.append({"role": "assistant", "content": reply_text})

        expected = turn.expected_lang or script.lang
        ratio = script_ratio(reply_text)
        detected = classify_lang(reply_text)
        records.append(
            TurnRecord(
                user=turn.user,
                assistant=reply_text,
                expected_lang=expected,
                detected_lang=detected,
                script_ratio=round(ratio, 4),
                lang_mirror_match=(detected == expected),
            )
        )

    transcript = DialogTranscript(
        script_id=script.id,
        lang=script.lang,
        title=script.title,
        turns=records,
    )
    raw_scores = judge(transcript)
    if asyncio.iscoroutine(raw_scores):
        raw_scores = await raw_scores

    scores = {k: float(raw_scores[k]) for k in RUBRIC_KEYS}
    mean_score = round(statistics.mean(scores.values()), 4)
    mirror_rate = round(
        sum(1 for r in records if r.lang_mirror_match) / max(1, len(records)),
        4,
    )
    return ScriptScore(
        script_id=script.id,
        lang=script.lang,
        scores=scores,
        mean_score=mean_score,
        lang_mirror_rate=mirror_rate,
        turns=records,
    )


async def evaluate_dialog_set(
    scripts: list[DialogScript],
    brain: BrainLike,
    judge: JudgeCallable,
    *,
    brain_name: str = "unknown",
) -> DialogResult:
    """Run all dialog scripts and aggregate persona.md §8 rubric scores."""
    if not scripts:
        raise ValueError("No dialog scripts provided")

    results: list[ScriptScore] = []
    for script in scripts:
        results.append(await run_script(script, brain, judge))

    rubric_items = {
        k: round(statistics.mean(s.scores[k] for s in results), 4)
        for k in RUBRIC_KEYS
    }
    rubric_mean = round(statistics.mean(rubric_items.values()), 4)
    all_turns = [t for s in results for t in s.turns]
    lang_mirror_rate = round(
        sum(1 for t in all_turns if t.lang_mirror_match) / max(1, len(all_turns)),
        4,
    )
    # persona.md §8: mean >= 4.0, no item < 3.5
    passed = rubric_mean >= 4.0 and all(v >= 3.5 for v in rubric_items.values())

    return DialogResult(
        brain=brain_name,
        n_scripts=len(results),
        rubric_mean=rubric_mean,
        rubric_items=rubric_items,
        lang_mirror_rate=lang_mirror_rate,
        passed=passed,
        scripts=results,
    )


def save_dialog_result(result: DialogResult, out_path: Path) -> Path:
    """Write DialogResult JSON (compatible with `scripts.bench.run g11`)."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(result.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return out_path


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Run Lyra v4 dialog rubric evaluation.")
    p.add_argument("--dialog-dir", type=Path, default=Path("eval/dialog"))
    p.add_argument("--out", type=Path, required=True, help="Output JSON path (for g11).")
    p.add_argument("--brain-name", default="api")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    scripts = load_dialog_scripts(args.dialog_dir)
    if not scripts:
        raise SystemExit(f"No dialog YAML scripts found in {args.dialog_dir}")
    raise SystemExit(
        "CLI execution requires wiring a BrainClient and judge callable; "
        "import `evaluate_dialog_set` or use `--help`."
    )


if __name__ == "__main__":
    raise SystemExit(main())
