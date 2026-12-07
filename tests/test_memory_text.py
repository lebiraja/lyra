"""Unicode-aware tokenising (audit 3.1): Tamil memories must be found."""

from backend.memory import extractor, neo4j_store
from backend.memory.text import slug, tokenize

TAMIL = "எனக்கு பிரியாணி ரொம்ப பிடிக்கும்"


def test_tokenize_keeps_tamil_words_whole():
    assert tokenize(TAMIL) == ["எனக்கு", "பிரியாணி", "ரொம்ப", "பிடிக்கும்"]


def test_tokenize_handles_english_digits_and_tanglish():
    assert tokenize("I like Biryani, ரொம்ப 2 times!") == ["i", "like", "biryani", "ரொம்ப", "2", "times"]


def test_tokenize_empty_and_punctuation_only():
    assert tokenize("") == []
    assert tokenize("?! ...") == []


def test_slug_is_stable_for_tamil():
    assert slug("பிரியாணி  Biryani!") == "பிரியாணி-biryani"
    assert slug("x" * 200) == "x" * 80



def test_neo4j_score_ranks_tamil_candidate():
    assert neo4j_store._score("பிரியாணி", TAMIL) > 0


def test_extractor_slug_distinguishes_tamil_values():
    assert extractor._slug("பிரியாணி") != extractor._slug("தோசை")
