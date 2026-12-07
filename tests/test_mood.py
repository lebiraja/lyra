"""Tests for backend/core/mood.py."""

import pytest

from backend.core.mood import (
    BASELINE_A,
    BASELINE_D,
    BASELINE_P,
    PADMood,
    affect_to_va,
    tag_to_tts_emotion,
)


def test_pad_baseline_and_decay():
    mood = PADMood(p=0.9, a=0.7, d=-0.3)
    # After 1 half-life (600 s), each axis moves halfway toward baseline
    mood.decay(600.0)
    assert mood.p == pytest.approx((0.9 + BASELINE_P) / 2, abs=1e-6)
    assert mood.a == pytest.approx((0.7 + BASELINE_A) / 2, abs=1e-6)
    assert mood.d == pytest.approx((-0.3 + BASELINE_D) / 2, abs=1e-6)


def test_pad_update_and_clamping():
    mood = PADMood()
    mood.update(user_valence=1.0, user_arousal=1.0, reply_mood_tag="happy")
    assert -1.0 <= mood.p <= 1.0
    assert -1.0 <= mood.a <= 1.0
    assert mood.p > BASELINE_P
    assert mood.a > BASELINE_A
    assert mood.default_tts_emotion() == "happy"

    sad_mood = PADMood(p=-0.2, a=0.0)
    sad_mood.update_from_labels(voice_label="sad", face_label="sad", reply_mood_tag="sad")
    assert sad_mood.p < -0.3
    assert sad_mood.default_tts_emotion() == "sad"


def test_tag_and_resolve_tts_emotion():
    assert tag_to_tts_emotion("happy") == "happy"
    assert tag_to_tts_emotion("sad") == "sad"
    assert tag_to_tts_emotion("surprised") == "surprised"
    assert tag_to_tts_emotion("calm") == "calm"
    assert tag_to_tts_emotion("unknown") is None

    neutral_pad = PADMood()  # (0.3, 0.1, 0.1) -> default_tts_emotion is None
    assert neutral_pad.default_tts_emotion() is None
    assert neutral_pad.resolve_tts_emotion(mood_tag="calm") == "calm"
    assert neutral_pad.resolve_tts_emotion(previous_emotion="happy") == "happy"


def test_affect_labels_and_now_line():
    v, a = affect_to_va("happy")
    assert v > 0 and a > 0
    assert affect_to_va("nonexistent") == (0.0, 0.0)

    mood = PADMood(p=0.2, a=0.1, d=0.1)
    assert mood.format_for_now() == "lyra_mood: P0.2 A0.1 D0.1"
