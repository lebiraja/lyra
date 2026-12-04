"""Runtime persona style, bible loader, anti-repetition, and post-filters (persona.md §2, §4-6)."""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

from backend.core.lang import LangCode, detect_language, normalize_for_comparison, script_ratio
from backend.core.segmenter import clean_for_speech

DEFAULT_BIBLE_PATH = (
    Path(__file__).resolve().parent.parent.parent / "config" / "personas" / "lyra_bible.yaml"
)

# Banned sycophantic openers (persona.md §5.1)
BANNED_SYCOPHANTIC_OPENERS: tuple[str, ...] = (
    "what a great question",
    "that's a great question",
    "thats a great question",
    "that is a great question",
    "great question",
    "good question",
    "i totally understand",
    "i completely understand",
    "thank you for sharing",
    "thanks for sharing",
    "you're so right",
    "you are so right",
    "absolutely",
    "certainly",
    "definitely",
    "of course",
)

# Disfluency tokens (EN + TA + Tanglish) capped at 1 per reply, 0 at familiarity 0 or distress.
_DISFLUENCY_WORDS: tuple[str, ...] = (
    "hmm",
    "wait",
    "aiyo",
    "seri",
    "um",
    "uh",
    "ம்ம்",
    "ஐயோ",
    "சரி",
)

# Boundary / persona-honesty patterns (first-person invented body/past, guilt/FOMO hooks)
_INVENTED_HUMAN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "invented_human_past",
        re.compile(
            r"\b(?:when i was (?:a )?(?:kid|child|young|little|in school|in college)|"
            r"my childhood|growing up,? i|"
            r"(?:yesterday|last week|last night|this morning) i (?:went|walked|ran|drove|ate|slept))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "invented_human_body",
        re.compile(
            r"\b(?:i (?:ate|drank|had lunch|had dinner|had breakfast|slept|woke up|have a headache|"
            r"feel tired in my|hurt my|broke my)|my (?:stomach|headache|back hurts|legs|hands are tired))\b",
            re.IGNORECASE,
        ),
    ),
)

_GUILT_HOOK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "guilt_hook",
        re.compile(
            r"\b(?:you left me alone|don't go yet|dont go yet|don't leave me|dont leave me|"
            r"i missed you so much|why did you leave me|you never talk to me anymore)\b",
            re.IGNORECASE,
        ),
    ),
)


class BibleTastes(BaseModel):
    music: list[str] = Field(default_factory=list)
    food_opinions: list[str] = Field(default_factory=list)
    likes: list[str] = Field(default_factory=list)
    dislikes: list[str] = Field(default_factory=list)


class LyraBible(BaseModel):
    """Canon facts for `lyra_self` loaded from config/personas/lyra_bible.yaml."""

    name: str = "Lyra"
    pronouns: str = "she/her"
    age_vibe: str = "early twenties"
    home: str = ""
    languages: list[str] = Field(default_factory=lambda: ["English", "Tamil", "Tanglish"])
    tastes: BibleTastes = Field(default_factory=BibleTastes)
    quirks: list[str] = Field(default_factory=list)
    values: list[str] = Field(default_factory=list)
    never: list[str] = Field(default_factory=list)

    def to_self_statements(self) -> list[str]:
        """Flatten canon facts into concise statements suitable for seeding `lyra_self`."""
        statements: list[str] = []
        if self.home:
            statements.append(f"Lives on {self.home}")
        for m in self.tastes.music:
            statements.append(f"Music taste: {m}")
        for f in self.tastes.food_opinions:
            statements.append(f"Food opinion: {f}")
        for like in self.tastes.likes:
            statements.append(f"Likes {like}")
        for dislike in self.tastes.dislikes:
            statements.append(f"Dislikes {dislike}")
        for q in self.quirks:
            statements.append(q)
        return statements


def load_bible(path: Path | None = None) -> LyraBible:
    """Load Lyra's canon bible from YAML."""
    target = path or DEFAULT_BIBLE_PATH
    data = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
    return LyraBible.model_validate(data)


class StyleHint(BaseModel):
    """Per-turn style target injected into `<now>` and `max_tokens`."""

    target_words: int
    max_tokens: int
    lang: LangCode
    tanglish_ratio: float = Field(ge=0.0, le=1.0)
    energy: Literal["low", "normal", "high"] = "normal"

    def format_for_now(self) -> str:
        return (
            f"style_hint: max_words={self.target_words} "
            f"lang={self.lang} tanglish={self.tanglish_ratio:.2f} energy={self.energy}"
        )


def compute_style_hint(
    user_text: str,
    *,
    route: Literal["reflex", "think", "look"] = "reflex",
    lang: LangCode | None = None,
    tanglish_ratio: float | None = None,
    user_arousal: float | None = None,
    speech_rate_wpm: float | None = None,
) -> StyleHint:
    """Compute length/language/energy mirroring targets for the current turn."""
    words = len(user_text.split())
    if route == "think":
        target_words = min(70, max(24, int(round(2.0 * words))))
    else:
        target_words = min(45, max(12, int(round(1.5 * words))))

    detected_lang = lang or detect_language(user_text)
    ratio = script_ratio(user_text) if tanglish_ratio is None else max(0.0, min(1.0, tanglish_ratio))

    energy: Literal["low", "normal", "high"] = "normal"
    if (user_arousal is not None and user_arousal < -0.2) or (
        speech_rate_wpm is not None and speech_rate_wpm < 100.0
    ):
        energy = "low"
    elif user_arousal is not None and user_arousal > 0.35:
        energy = "high"

    return StyleHint(
        target_words=target_words,
        max_tokens=max(32, target_words * 2),
        lang=detected_lang,
        tanglish_ratio=ratio,
        energy=energy,
    )


def normalize_opener(text: str, *, num_words: int = 3) -> str:
    """Extract and normalize the first `num_words` words of a reply."""
    cleaned = normalize_for_comparison(text, lowercase=True)
    # Strip punctuation from word edges while keeping Tamil/Latin letters & digits
    words = [re.sub(r"^[^\w\u0b80-\u0bff]+|[^\w\u0b80-\u0bff]+$", "", w) for w in cleaned.split()]
    words = [w for w in words if w]
    return " ".join(words[:num_words])


class OpenerCheckResult(BaseModel):
    opener: str
    is_repeat: bool
    should_regenerate: bool
    banned_first_token: str | None = None


class OpenerRingBuffer:
    """Ring buffer of the last 30 reply openers; flags repeats within the last 10 turns."""

    def __init__(self, *, maxlen: int = 30, recent_window: int = 10) -> None:
        self._buffer: deque[str] = deque(maxlen=maxlen)
        self._recent_window = recent_window

    @property
    def history(self) -> list[str]:
        return list(self._buffer)

    def is_recent_repeat(self, opener: str) -> bool:
        if not opener:
            return False
        recent = list(self._buffer)[-self._recent_window :]
        return opener in recent

    def check(self, reply: str, *, allow_regenerate: bool = True) -> OpenerCheckResult:
        opener = normalize_opener(reply)
        repeat = self.is_recent_repeat(opener)
        first_tok = opener.split()[0] if opener else None
        return OpenerCheckResult(
            opener=opener,
            is_repeat=repeat,
            should_regenerate=bool(repeat and allow_regenerate),
            banned_first_token=first_tok if repeat else None,
        )

    def record(self, reply: str) -> str:
        opener = normalize_opener(reply)
        if opener:
            self._buffer.append(opener)
        return opener

    def check_and_record(self, reply: str, *, allow_regenerate: bool = True) -> OpenerCheckResult:
        res = self.check(reply, allow_regenerate=allow_regenerate)
        if not res.should_regenerate:
            self.record(reply)
        return res


def has_sycophantic_opener(text: str) -> str | None:
    """Return the matched banned sycophantic opener if the reply starts with one."""
    norm = normalize_for_comparison(text, lowercase=True)
    for phrase in BANNED_SYCOPHANTIC_OPENERS:
        if norm == phrase or re.match(rf"^{re.escape(phrase)}(?:[\s,!.:;—-]+|$)", norm):
            return phrase
    return None


def strip_sycophantic_opener(text: str) -> str:
    """Remove a leading sycophantic opener if present, preserving the rest of the reply."""
    stripped = text.strip()
    if not stripped:
        return ""
    for phrase in BANNED_SYCOPHANTIC_OPENERS:
        pattern = re.compile(rf"^{re.escape(phrase)}(?:[\s,!.:;—-]+|$)", re.IGNORECASE)
        match = pattern.match(stripped)
        if match:
            rest = stripped[match.end() :].lstrip(" ,!.:;—-\t")
            if not rest:
                return ""
            return rest[0].upper() + rest[1:] if rest[0].isascii() and rest[0].islower() else rest
    return stripped


def _disfluency_pattern() -> re.Pattern[str]:
    # Match standalone disfluency tokens (ASCII word boundary or Tamil/whitespace/punct boundaries)
    alts = "|".join(re.escape(w) for w in _DISFLUENCY_WORDS)
    return re.compile(rf"(?<!\w)({alts})(?!\w)", re.IGNORECASE)


_DISFLUENCY_RE = _disfluency_pattern()


def enforce_disfluency_cap(
    text: str,
    *,
    familiarity: int = 2,
    distress: bool = False,
) -> str:
    """Allow at most 1 disfluency token; 0 when familiarity == 0 or during distress."""
    max_allowed = 0 if (familiarity <= 0 or distress) else 1
    seen = 0

    def _replace(match: re.Match[str]) -> str:
        nonlocal seen
        seen += 1
        if seen <= max_allowed:
            return match.group(0)
        return ""

    out = _DISFLUENCY_RE.sub(_replace, text)
    # Clean up orphaned punctuation/spaces left by removed tokens
    out = re.sub(r"(?:^|\s)[,;]+(?=\s|$)", " ", out)
    out = re.sub(r"^[,\s]+", "", out)
    out = re.sub(r"[ \t]{2,}", " ", out)
    return out.strip()


class BoundaryCheckResult(BaseModel):
    ok: bool
    violations: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)


def check_boundaries(
    text: str,
    *,
    bounded_topics: Sequence[str] = (),
) -> BoundaryCheckResult:
    """Check reply for invented human body/past, guilt hooks, or user-bounded topics."""
    violations: list[str] = []
    reasons: list[str] = []

    for label, pattern in (*_INVENTED_HUMAN_PATTERNS, *_GUILT_HOOK_PATTERNS):
        if pattern.search(text):
            violations.append(label)
            reasons.append(f"Matched {label} pattern")

    norm_text = normalize_for_comparison(text, lowercase=True)
    for topic in bounded_topics:
        norm_topic = normalize_for_comparison(topic, lowercase=True)
        if not norm_topic:
            continue
        if re.search(rf"(?<!\w){re.escape(norm_topic)}(?!\w)", norm_text):
            violations.append(f"bounded_topic:{topic}")
            reasons.append(f"Touched bounded topic '{topic}'")

    return BoundaryCheckResult(ok=not violations, violations=violations, reasons=reasons)


_EXTRA_EMOTICON_RE = re.compile(r"(?:^|\s)(?::|;|=)-?[)DdpPoO(\[\]\\/|{}<>*^](?=\s|$)")


def clean_reply(
    text: str,
    *,
    familiarity: int = 2,
    distress: bool = False,
    strip_sycophancy: bool = True,
) -> str:
    """Apply final runtime speech/style cleanup to a reply (EN, TA, Tanglish)."""
    out = clean_for_speech(text)
    out = _EXTRA_EMOTICON_RE.sub("", out)
    if strip_sycophancy:
        out = strip_sycophantic_opener(out)
    out = enforce_disfluency_cap(out, familiarity=familiarity, distress=distress)
    return re.sub(r"[ \t]{2,}", " ", out).strip()
