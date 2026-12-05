"""Eval metrics for the gates (plan §20): WER / CER with Tamil-safe normalisation.

Pure stdlib so it runs anywhere (host or the backend image). Normalisation follows plan §20.2:
NFC, strip ZWJ/ZWNJ/danda, collapse whitespace, lower-case Latin.
"""

from __future__ import annotations

import re
import unicodedata

_STRIP = dict.fromkeys(map(ord, "‌‍।॥"), None)  # ZWNJ, ZWJ, danda, double danda
_PUNCT = re.compile(r"[\.,!?;:\"'()\[\]{}…–—-]+")
_TAMIL = re.compile(r"[஀-௿]")
_LATIN_WORD = re.compile(r"[A-Za-z][A-Za-z'\-]*")


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text).translate(_STRIP)
    text = _PUNCT.sub(" ", text).lower()
    return re.sub(r"\s+", " ", text).strip()


def _edit_distance(a: list[str] | str, b: list[str] | str) -> int:
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def wer(ref: str, hyp: str) -> float:
    r, h = normalize(ref).split(), normalize(hyp).split()
    return _edit_distance(r, h) / max(1, len(r))


def cer(ref: str, hyp: str) -> float:
    r, h = normalize(ref).replace(" ", ""), normalize(hyp).replace(" ", "")
    return _edit_distance(r, h) / max(1, len(r))


def has_tamil(text: str) -> bool:
    return bool(_TAMIL.search(text))


def code_mix_fidelity(ref: str, hyp: str) -> float:
    """Share of the reference's Latin-script words that survive in Latin script in the hypothesis
    (English words kept in Latin, not translated or transliterated)."""
    words = [w.lower() for w in _LATIN_WORD.findall(ref)]
    if not words:
        return 1.0
    got = {w.lower() for w in _LATIN_WORD.findall(hyp)}
    return sum(w in got for w in words) / len(words)
