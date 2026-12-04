"""Sentence segmenter: streaming cuts, abbreviations, flush, max-chunk valve."""

from backend.core.segmenter import MAX_CHUNK_CHARS, SentenceSegmenter


def test_emits_sentence_on_boundary():
    seg = SentenceSegmenter()
    out = seg.feed("Life is not a problem to be solved. It is a reality")
    assert out == ["Life is not a problem to be solved."]
    assert seg.flush() == ["It is a reality"]


def test_accumulates_across_deltas():
    seg = SentenceSegmenter()
    assert seg.feed("Courage is ") == []
    assert seg.feed("not the absence of fear") == []
    assert seg.feed(". And then") == ["Courage is not the absence of fear."]


def test_short_fragments_not_emitted_alone():
    seg = SentenceSegmenter()
    # "Yes." is under the min length, held until more text arrives
    assert seg.feed("Yes. ") == []
    out = seg.feed("That feeling is worth examining closely. ")
    assert out == ["Yes. That feeling is worth examining closely."]


def test_abbreviations_do_not_split():
    seg = SentenceSegmenter()
    out = seg.feed("Think about what Dr. Frankl wrote in his book. More text")
    assert out == ["Think about what Dr. Frankl wrote in his book."]


def test_question_and_exclamation_boundaries():
    seg = SentenceSegmenter()
    out = seg.feed("What do you actually control here? Quite a lot! And more")
    assert out == ["What do you actually control here?", "Quite a lot!"]


def test_max_chunk_safety_valve():
    seg = SentenceSegmenter()
    long_text = ("word " * 80) + "tail, " + ("word " * 20)
    out = seg.feed(long_text)
    assert out, "oversized chunk should be force-cut"
    assert all(len(s) <= MAX_CHUNK_CHARS + 1 for s in out)


def test_clean_for_speech_strips_emphasis():
    from backend.core.segmenter import clean_for_speech

    assert clean_for_speech("That is *really* important.") == "That is really important."
    assert clean_for_speech("Use `code` here") == "Use code here"
    assert clean_for_speech("**Bold** and _italic_") == "Bold and italic"


def test_clean_for_speech_strips_list_and_heading_marks():
    from backend.core.segmenter import clean_for_speech

    assert clean_for_speech("- first point") == "first point"
    assert clean_for_speech("## Heading") == "Heading"
    assert clean_for_speech("1. numbered") == "numbered"


def test_clean_for_speech_leaves_plain_text():
    from backend.core.segmenter import clean_for_speech

    plain = "What you're describing isn't failure, it's a gap."
    assert clean_for_speech(plain) == plain
    # Tamil text untouched
    assert clean_for_speech("வணக்கம், நண்பரே.") == "வணக்கம், நண்பரே."


def test_flush_empty():
    assert SentenceSegmenter().flush() == []


def test_clause_segmenter_first_chunk_cuts_at_clause_after_3_words():
    from backend.core.segmenter import ClauseSegmenter

    seg = ClauseSegmenter()
    # "Wait," is only 1 word -> held; "Wait, I hear you," is 4 words (>= 3) -> emitted
    assert seg.feed("Wait, ") == []
    out = seg.feed("I hear you, and we can look at that. Next sentence")
    assert out == ["Wait, I hear you,", "and we can look at that."]
    assert seg.flush() == ["Next sentence"]


def test_clause_segmenter_first_chunk_caps_at_9_words():
    from backend.core.segmenter import ClauseSegmenter

    seg = ClauseSegmenter()
    out = seg.feed("one two three four five six seven eight nine ten eleven. ")
    assert out == ["one two three four five six seven eight nine"]
    assert seg.flush() == ["ten eleven."]


def test_tamil_punctuation_danda_and_clauses():
    from backend.core.segmenter import ClauseSegmenter

    seg = SentenceSegmenter()
    out = seg.feed("வணக்கம் நண்பரே। நீங்கள் எப்படி இருக்கிறீர்கள்? நலமா")
    assert out == ["வணக்கம் நண்பரே।", "நீங்கள் எப்படி இருக்கிறீர்கள்?"]
    assert seg.flush() == ["நலமா"]

    cseg = ClauseSegmenter()
    out2 = cseg.feed("இன்னைக்கு ரொம்ப காலைல, நான் சீக்கிரம் எழுந்தேன். அப்புறம் காபி குடிச்சேன்!")
    assert out2 == ["இன்னைக்கு ரொம்ப காலைல,", "நான் சீக்கிரம் எழுந்தேன்.", "அப்புறம் காபி குடிச்சேன்!"]

