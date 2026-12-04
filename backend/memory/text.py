"""Unicode-aware text helpers shared by retrieval, extraction and the graph store.

The old `[a-z0-9]+` tokeniser produced zero tokens for Tamil (audit 3.1). Tamil vowel signs
are combining marks (category M*), which `str.isalnum()` rejects, so they are kept explicitly.
"""

from __future__ import annotations

import math
import unicodedata
from collections import Counter


def tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    current: list[str] = []
    for ch in unicodedata.normalize("NFC", text).lower():
        if ch.isalnum() or unicodedata.category(ch).startswith("M"):
            current.append(ch)
        elif current:
            tokens.append("".join(current))
            current = []
    if current:
        tokens.append("".join(current))
    return tokens


def slug(text: str, max_len: int = 80) -> str:
    return "-".join(tokenize(text))[:max_len]


def lexical_score(query: str, candidate: str) -> float:
    """Cosine similarity over token counts."""
    q = Counter(tokenize(query))
    c = Counter(tokenize(candidate))
    if not q or not c:
        return 0.0
    dot = sum(q[token] * c[token] for token in q)
    q_norm = math.sqrt(sum(value * value for value in q.values()))
    c_norm = math.sqrt(sum(value * value for value in c.values()))
    return dot / (q_norm * c_norm)


def estimate_tokens(text: str) -> int:
    """Rough token count: ~4 chars/token for Latin, ~1.5 for Tamil and other non-ASCII scripts."""
    ascii_chars = sum(1 for ch in text if ord(ch) < 128)
    return math.ceil(ascii_chars / 4 + (len(text) - ascii_chars) / 1.5)
