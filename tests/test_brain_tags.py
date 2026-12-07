"""Tests for ControlTagParser and ReissueGuard."""

import pytest

from backend.core.brain.tags import ControlTagParser, ReissueGuard


def test_control_tag_parser_basic_tags() -> None:
    p = ControlTagParser()
    out = p.feed("[mood:happy][think] Let me check that.") + p.flush()
    assert p.route == "think"
    assert p.mood == "happy"
    assert out == "Let me check that."


def test_control_tag_parser_split_across_chunks() -> None:
    p = ControlTagParser()
    chunks = ["[mo", "od:sur", "prised] [lo", "ok] Look ", "at this!"]
    out = "".join(p.feed(c) for c in chunks) + p.flush()
    assert p.route == "look"
    assert p.mood == "surprised"
    assert out == "Look at this!"


def test_control_tag_parser_ignores_and_strips_after_8_tokens() -> None:
    p = ControlTagParser()
    text = "one two three four five six seven eight [think] [mood:sad] nine ten."
    out = p.feed(text) + p.flush()
    assert p.route == "reflex"
    assert p.mood is None
    assert "[think]" not in out
    assert "[mood:sad]" not in out
    assert "one two three four five six seven eight" in out
    assert "nine ten." in out


def test_control_tag_parser_preserves_non_control_brackets() -> None:
    p = ControlTagParser()
    out = p.feed("[laughs] That was [1] funny [unclosed") + p.flush()
    assert p.route == "reflex"
    assert p.mood is None
    assert out == "[laughs] That was [1] funny [unclosed"


def test_reissue_guard_allows_at_most_one() -> None:
    guard = ReissueGuard(max_reissues=1)
    assert guard.can_reissue() is True
    assert guard.try_reissue() is True
    assert guard.can_reissue() is False
    assert guard.try_reissue() is False
    assert guard.count == 1
