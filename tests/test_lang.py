"""Tests for backend.core.lang (script ratio, TTS routing, Tamil normalization)."""

import unicodedata

from backend.core.lang import (
    chunk_tts_language,
    count_scripts,
    detect_language,
    normalize_danda,
    normalize_for_comparison,
    normalize_nfc,
    script_ratio,
    strip_zwj_zwnj,
)


def test_pure_english():
    text = "Hello, how are you doing today?"
    assert detect_language(text) == "en"
    assert script_ratio(text) == 0.0
    assert chunk_tts_language(text) == "English"


def test_pure_tamil():
    text = "வணக்கம், நீங்கள் எப்படி இருக்கிறீர்கள்?"
    assert detect_language(text) == "ta"
    assert script_ratio(text) == 1.0
    assert chunk_tts_language(text) == "Tamil"


def test_tanglish_mixed_script_routes_to_mix_and_tamil_tts():
    # Roughly balanced Tamil + English words
    text = "Today morning office-ல ரொம்ப work இருக்கு"
    ta, la = count_scripts(text)
    r = script_ratio(text)
    assert ta > 0 and la > 0
    assert 0.1 < r < 0.6
    assert detect_language(text) == "mix"
    assert chunk_tts_language(text) == "Tamil"


def test_tanglish_mostly_tamil_with_few_english_words():
    text = "நான் நாளைக்கு morning gym போறேன், நீயும் வரியா?"
    assert script_ratio(text) >= 0.6
    assert detect_language(text) == "ta"
    assert chunk_tts_language(text) == "Tamil"


def test_tanglish_mostly_english_with_one_tamil_word():
    # If r <= 0.1, detect_language -> "en", but chunk_tts_language -> "Tamil"
    text = "I was really tired after the meeting, அதான்"
    r = script_ratio(text)
    assert r <= 0.15  # check boundary behavior explicitly below
    # Construct exact <= 0.1 case: 18 latin, 2 tamil => 2/20 = 0.1
    exact = "abcdefghijklmnopqr " + "அஆ"
    assert script_ratio(exact) == 0.1
    assert detect_language(exact) == "en"
    assert chunk_tts_language(exact) == "Tamil"


def test_boundary_ratios():
    # r == 0.6 -> "ta" (6 tamil, 4 latin)
    ta_boundary = "அஆஇஈஉஊ abcd"
    assert script_ratio(ta_boundary) == 0.6
    assert detect_language(ta_boundary) == "ta"

    # Just below 0.6 -> "mix" (5 tamil, 4 latin => 5/9 ~= 0.555)
    mix_high = "அஆஇஈஉ abcd"
    assert detect_language(mix_high) == "mix"

    # Just above 0.1 -> "mix" (2 tamil, 17 latin => 2/19 ~= 0.105)
    mix_low = "அஆ abcdefghijklmnopq"
    assert detect_language(mix_low) == "mix"


def test_empty_and_punctuation_only():
    assert script_ratio("") == 0.0
    assert detect_language("") == "en"
    assert detect_language("12345 !?.", default="ta") == "ta"
    assert chunk_tts_language("12345 !?.") == "English"


def test_nfc_and_zwj_zwnj_and_danda_helpers():
    # NFD vs NFC for Tamil: 'கொ' can be decomposed or precomposed
    nfd = unicodedata.normalize("NFD", "கொஞ்சம்")
    nfc = normalize_nfc(nfd)
    assert unicodedata.is_normalized("NFC", nfc)
    assert nfc == unicodedata.normalize("NFC", "கொஞ்சம்")

    # ZWJ / ZWNJ stripping
    with_zw = "வணக்\u200dகம்\u200c"
    assert strip_zwj_zwnj(with_zw) == "வணக்கம்"

    # Danda normalization
    assert normalize_danda("வணக்கம்। நன்றி॥") == "வணக்கம். நன்றி."

    # Combined comparison normalization
    a = "  Vanakkam\u200d  வணக்\u200cகம்।  "
    b = "vanakkam வணக்கம்."
    assert normalize_for_comparison(a) == normalize_for_comparison(b)
