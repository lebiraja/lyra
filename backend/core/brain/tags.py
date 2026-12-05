"""Streaming ControlTagParser and ReissueGuard for [think], [look], [mood:*] (plan §6.4)."""

from __future__ import annotations

import re
from typing import Literal

RouteType = Literal["reflex", "think", "look"]
MoodType = Literal["happy", "sad", "surprised", "calm"]

_CONTROL_TAGS = (
    "[think]",
    "[look]",
    "[mood:happy]",
    "[mood:sad]",
    "[mood:surprised]",
    "[mood:calm]",
)
_CONTROL_TAG_RE = re.compile(r"^\[(think|look|mood:(happy|sad|surprised|calm))\]$")


def _is_tag_prefix(fragment: str) -> bool:
    return any(tag.startswith(fragment) for tag in _CONTROL_TAGS)


class ControlTagParser:
    """Streaming parser that extracts and strips control tags within the first 8 tokens."""

    def __init__(self, *, max_token_window: int = 8) -> None:
        self.max_token_window = max_token_window
        self.route: RouteType = "reflex"
        self.mood: MoodType | None = None
        self._buffer: str = ""
        self._tokens_seen: int = 0
        self._in_word: bool = False
        self._emitted_any: bool = False
        self._stripped_leading_tag: bool = False

    def _count_tokens(self, text: str) -> None:
        for ch in text:
            if ch.isspace():
                self._in_word = False
            elif not self._in_word:
                self._tokens_seen += 1
                self._in_word = True

    def _apply_tag(self, inner: str, mood_val: str | None) -> None:
        if self._tokens_seen >= self.max_token_window:
            return
        if inner == "think" and self.route == "reflex":
            self.route = "think"
        elif inner == "look" and self.route == "reflex":
            self.route = "look"
        elif mood_val is not None:
            self.mood = mood_val  # type: ignore[assignment]

    def feed(self, chunk: str) -> str:
        """Feed a text delta and return the sanitized text ready for TTS/UI."""
        if not chunk:
            return ""
        self._buffer += chunk
        out_parts: list[str] = []

        while self._buffer:
            bracket_idx = self._buffer.find("[")
            if bracket_idx == -1:
                text = self._buffer
                self._buffer = ""
                if self._stripped_leading_tag and not self._emitted_any:
                    text = text.lstrip()
                if text:
                    self._count_tokens(text)
                    self._emitted_any = True
                    out_parts.append(text)
                break

            if bracket_idx > 0:
                prefix = self._buffer[:bracket_idx]
                self._buffer = self._buffer[bracket_idx:]
                if self._stripped_leading_tag and not self._emitted_any:
                    prefix = prefix.lstrip()
                if prefix:
                    self._count_tokens(prefix)
                    self._emitted_any = True
                    out_parts.append(prefix)

            # Now self._buffer starts with '['
            close_idx = self._buffer.find("]")
            if close_idx != -1:
                candidate = self._buffer[: close_idx + 1]
                match = _CONTROL_TAG_RE.match(candidate)
                if match:
                    self._apply_tag(match.group(1), match.group(2))
                    self._buffer = self._buffer[close_idx + 1 :]
                    if not self._emitted_any:
                        self._stripped_leading_tag = True
                    continue
                # Not a control tag (e.g. [laughs] or [1]); emit up to ']'
                self._buffer = self._buffer[close_idx + 1 :]
                self._count_tokens(candidate)
                self._emitted_any = True
                out_parts.append(candidate)
                continue

            # No ']' yet: hold if buffer is a prefix of any control tag
            if _is_tag_prefix(self._buffer):
                break

            # Cannot be a control tag; emit '[' and continue scanning
            self._buffer = self._buffer[1:]
            self._count_tokens("[")
            self._emitted_any = True
            out_parts.append("[")

        return "".join(out_parts)

    def flush(self) -> str:
        """Flush any remaining buffered text at end of stream."""
        if not self._buffer:
            return ""
        text = self._buffer
        self._buffer = ""
        if self._stripped_leading_tag and not self._emitted_any:
            text = text.lstrip()
        if text:
            self._count_tokens(text)
            self._emitted_any = True
        return text


class ReissueGuard:
    """Bounds turn re-issues (from [think] / [look]) to at most max_reissues (default 1)."""

    def __init__(self, max_reissues: int = 1) -> None:
        if max_reissues < 0:
            raise ValueError("max_reissues must be >= 0")
        self.max_reissues = max_reissues
        self.count = 0

    def can_reissue(self) -> bool:
        return self.count < self.max_reissues

    def try_reissue(self) -> bool:
        if self.count >= self.max_reissues:
            return False
        self.count += 1
        return True
