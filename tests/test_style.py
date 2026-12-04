"""Tests for backend/core/style.py (EN, TA, Tanglish)."""

from backend.core.style import (
    BANNED_SYCOPHANTIC_OPENERS,
    OpenerRingBuffer,
    check_boundaries,
    clean_reply,
    compute_style_hint,
    enforce_disfluency_cap,
    has_sycophantic_opener,
    normalize_opener,
    strip_sycophantic_opener,
)


def test_style_hint_length_and_language_mirroring():
    # Short EN reflex turn -> floor 12 words
    en_hint = compute_style_hint("Hey, what's up?")
    assert en_hint.target_words == 12
    assert en_hint.lang == "en"
    assert en_hint.tanglish_ratio == 0.0
    assert en_hint.energy == "normal"
    assert "max_words=12" in en_hint.format_for_now()

    # Long EN reflex turn -> capped at 45 words
    long_msg = " ".join(["word"] * 40)
    long_hint = compute_style_hint(long_msg, route="reflex")
    assert long_hint.target_words == 45

    # Think turn -> capped at 70 words
    think_hint = compute_style_hint(long_msg, route="think")
    assert think_hint.target_words == 70

    # Tamil input
    ta_hint = compute_style_hint("இன்னைக்கு ரொம்ப டயர்டா இருக்கு")
    assert ta_hint.lang == "ta"
    assert ta_hint.tanglish_ratio >= 0.6

    # Tanglish input
    mix_hint = compute_style_hint("இன்னைக்கு work romba heavy ah irukku")
    assert mix_hint.lang == "mix"
    assert 0.1 < mix_hint.tanglish_ratio < 0.6


def test_style_hint_energy_matching():
    low = compute_style_hint("tired today", user_arousal=-0.4, speech_rate_wpm=85.0)
    assert low.energy == "low"

    high = compute_style_hint("we shipped it!", user_arousal=0.6, speech_rate_wpm=150.0)
    assert high.energy == "high"


def test_opener_ring_buffer_detects_recent_repeats():
    buf = OpenerRingBuffer(maxlen=30, recent_window=10)
    assert normalize_opener("Hey! How's it going?") == "hey how's it"

    res1 = buf.check_and_record("Hey, how is the build going?")
    assert not res1.is_repeat
    assert not res1.should_regenerate

    # Repeat within 10 turns triggers regenerate
    res2 = buf.check_and_record("Hey, how is your day?")
    assert res2.is_repeat
    assert res2.should_regenerate
    assert res2.banned_first_token == "hey"

    # With allow_regenerate=False ("else accept"), it records anyway
    res3 = buf.check_and_record("Hey, how is your day?", allow_regenerate=False)
    assert res3.is_repeat
    assert not res3.should_regenerate

    # Push 10 distinct turns; old opener falls out of 10-turn window
    for i in range(10):
        buf.check_and_record(f"Turn {i} went well today")

    res4 = buf.check_and_record("Hey, how is the build going?")
    assert not res4.is_repeat
    assert len(buf.history) <= 30


def test_sycophantic_openers_detected_and_stripped():
    assert "great question" in BANNED_SYCOPHANTIC_OPENERS
    assert has_sycophantic_opener("Great question! Let's break it down.") == "great question"
    assert has_sycophantic_opener("I totally understand, that sounds rough.") == "i totally understand"
    assert has_sycophantic_opener("Wait, why did they do that?") is None

    assert strip_sycophantic_opener("Great question! Try restarting it.") == "Try restarting it."
    assert strip_sycophantic_opener("Absolutely, I can help with that.") == "I can help with that."


def test_disfluency_cap_en_ta_tanglish():
    # Familiarity >= 1, no distress -> max 1
    out = enforce_disfluency_cap("Hmm, wait, aiyo that broke again.", familiarity=2, distress=False)
    assert out.lower().startswith("hmm")
    assert "wait" not in out.lower()
    assert "aiyo" not in out.lower()

    # Familiarity 0 -> 0 disfluencies
    out0 = enforce_disfluency_cap("Aiyo, that sounds annoying.", familiarity=0, distress=False)
    assert "aiyo" not in out0.lower()
    assert "that sounds annoying." in out0

    # Distress -> 0 disfluencies
    out_d = enforce_disfluency_cap("ம்ம், சரி, நான் கூட இருக்கேன்.", familiarity=3, distress=True)
    assert "ம்ம்" not in out_d
    assert "சரி" not in out_d
    assert "நான் கூட இருக்கேன்." in out_d


def test_boundary_post_filter():
    assert check_boundaries("That sounds tough, how did the interview go?").ok

    past = check_boundaries("When I was a kid I loved the beach.")
    assert not past.ok
    assert "invented_human_past" in past.violations

    body = check_boundaries("I ate dosa this morning and my stomach hurts.")
    assert not body.ok
    assert "invented_human_body" in body.violations

    guilt = check_boundaries("Don't go yet, you left me alone all day.")
    assert not guilt.ok
    assert "guilt_hook" in guilt.violations

    topic = check_boundaries("How is your ex doing?", bounded_topics=["ex", "salary"])
    assert not topic.ok
    assert "bounded_topic:ex" in topic.violations


def test_clean_reply_en_ta_tanglish():
    raw_en = "Great question! *Hmm*, wait, check the **logs** 😊"
    cleaned_en = clean_reply(raw_en, familiarity=2)
    assert "Great question" not in cleaned_en
    assert "*" not in cleaned_en
    assert "😊" not in cleaned_en
    assert "wait" not in cleaned_en.lower()

    raw_ta = "சரி, ம்ம், **இப்போ** பார்க்கலாம் :)"
    cleaned_ta = clean_reply(raw_ta, familiarity=1)
    assert "*" not in cleaned_ta
    assert ":)" not in cleaned_ta
    assert "சரி" in cleaned_ta
    assert "ம்ம்" not in cleaned_ta

    raw_mix = "Aiyo, wait, அந்த **bug** fix பண்ணிடலாம்!"
    cleaned_mix = clean_reply(raw_mix, familiarity=2)
    assert "Aiyo" in cleaned_mix
    assert "wait" not in cleaned_mix.lower()
    assert "**" not in cleaned_mix
