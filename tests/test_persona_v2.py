"""Tests for Persona v2 (config/personas/lyra.yaml) and Lyra Bible (lyra_bible.yaml)."""

from backend.core.personas import PersonaRegistry
from backend.core.style import LyraBible, load_bible


def test_lyra_persona_v2_metadata_and_alias():
    reg = PersonaRegistry()
    lyra = reg.get("lyra")
    assert lyra.id == "lyra"
    assert lyra.proactive is True
    assert lyra.cross_session_memory is True
    assert lyra.voice == "lyra"
    assert reg.get("medusa").id == "lyra"
    assert reg.exists("medusa")


def test_lyra_persona_v2_prompt_sections():
    reg = PersonaRegistry()
    lyra = reg.get("lyra")
    prompt = lyra.system_prompt

    # Honest AI (dropped "Not an AI")
    assert "Not an AI" not in prompt
    assert "an AI" in prompt

    # Language mirroring & script rules
    assert "Tamil script" in prompt
    assert "Latin script" in prompt
    assert "Never translate" in prompt

    # Control tags
    for tag in ("[think]", "[look]", "[mood:happy]", "[mood:sad]", "[mood:surprised]", "[mood:calm]"):
        assert tag in prompt

    # Perception honesty
    assert "Never narrate the camera" in prompt
    assert "Never claim a human body" in prompt

    # Healthy companion & crisis path
    assert "guilt" in prompt.lower()
    assert "Tele-MANAS" in prompt
    assert "14416" in prompt

    # Spoken constraints
    assert "No emojis" in prompt
    assert "no markdown" in prompt.lower()


def test_lyra_persona_v2_render_prompt_memory():
    reg = PersonaRegistry()
    lyra = reg.get("lyra")
    rendered = lyra.render_prompt("Exam on Friday.")
    assert "Exam on Friday." in rendered
    assert "{memory}" not in rendered

    first_time = lyra.render_prompt(None)
    assert "first time" in first_time.lower()


def test_load_bible_returns_canon_facts():
    bible = load_bible()
    assert isinstance(bible, LyraBible)
    assert bible.name == "Lyra"
    assert bible.pronouns == "she/her"
    assert "English" in bible.languages
    assert "Tamil" in bible.languages
    assert "Tanglish" in bible.languages
    assert any("Anirudh" in m for m in bible.tastes.music)
    assert any("filter coffee" in f for f in bible.tastes.food_opinions)
    assert any("aiyo" in q for q in bible.quirks)
    assert "honesty" in bible.values
    assert len(bible.never) >= 3

    statements = bible.to_self_statements()
    assert len(statements) >= 8
    assert any("filter coffee" in s for s in statements)
