"""Language detection, script ratio, TTS language routing, and Tamil text normalization."""

from __future__ import annotations

import re
import unicodedata
from typing import Literal

LangCode = Literal["en", "ta", "mix"]
TTSLanguage = Literal["Tamil", "English"]

_TAMIL_RE = re.compile(r"[\u0b80-\u0bff]")
_LATIN_RE = re.compile(r"[A-Za-z]")
_ZW_RE = re.compile(r"[\u200c\u200d]")
_DANDA_RE = re.compile(r"[\u0964\u0965]")
_WHITESPACE_RE = re.compile(r"\s+")

TA_THRESHOLD = 0.6
EN_THRESHOLD = 0.1


def count_scripts(text: str) -> tuple[int, int]:
    """Return (tamil_count, latin_count) for the given text."""
    ta = len(_TAMIL_RE.findall(text))
    la = len(_LATIN_RE.findall(text))
    return ta, la


def script_ratio(text: str) -> float:
    """Return r = tamil / (tamil + latin) in [0.0, 1.0]. Returns 0.0 if no letters."""
    ta, la = count_scripts(text)
    total = ta + la
    if total == 0:
        return 0.0
    return ta / total


def detect_language(text: str, *, default: LangCode = "en") -> LangCode:
    """Classify text into 'ta', 'en', or 'mix' based on script ratio.

    r >= 0.6 -> 'ta'
    r <= 0.1 -> 'en'
    else     -> 'mix'
    """
    ta, la = count_scripts(text)
    if ta + la == 0:
        return default
    r = ta / (ta + la)
    if r >= TA_THRESHOLD:
        return "ta"
    if r <= EN_THRESHOLD:
        return "en"
    return "mix"


def chunk_tts_language(text: str) -> TTSLanguage:
    """Return 'Tamil' if text contains any Tamil-script character, else 'English'."""
    return "Tamil" if _TAMIL_RE.search(text) else "English"


def normalize_nfc(text: str) -> str:
    """Normalize Unicode text to NFC form."""
    return unicodedata.normalize("NFC", text)


def strip_zwj_zwnj(text: str) -> str:
    """Remove Zero-Width Non-Joiner (U+200C) and Zero-Width Joiner (U+200D)."""
    return _ZW_RE.sub("", text)


def normalize_danda(text: str, replacement: str = ".") -> str:
    """Replace danda (U+0964) and double danda (U+0965) with replacement."""
    return _DANDA_RE.sub(replacement, text)


def normalize_for_comparison(text: str, *, lowercase: bool = True) -> str:
    """Normalize Tamil/English text for equality/similarity comparison.

    Applies NFC normalization, removes ZWJ/ZWNJ, normalizes dandas to '.',
    collapses whitespace, and optionally casefolds.
    """
    out = normalize_nfc(text)
    out = strip_zwj_zwnj(out)
    out = normalize_danda(out, ".")
    out = _WHITESPACE_RE.sub(" ", out).strip()
    if lowercase:
        out = out.casefold()
    return out
