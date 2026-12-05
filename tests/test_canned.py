"""Tests for backend/core/canned.py."""

import random
import re

from backend.core.canned import CANNED_LINES, CannedRegistry, pick, prerender

_TAMIL_RE = re.compile(r"[\u0b80-\u0bff]")


def test_all_required_kinds_and_languages_present():
    required = {
        "ack_think",
        "lag",
        "down",
        "didnt_catch",
        "voice_tired",
        "not_sure",
        "crisis_support",
    }
    assert required.issubset(CANNED_LINES.keys())
    for kind in required:
        for lang in ("en", "ta", "mix"):
            variants = CANNED_LINES[kind][lang]
            assert len(variants) >= 2
            if lang in ("ta", "mix"):
                assert all(_TAMIL_RE.search(v) for v in variants), f"{kind}/{lang} must use Tamil script"

    for lang in ("en", "ta", "mix"):
        assert all("14416" in v for v in CANNED_LINES["crisis_support"][lang])


def test_pick_has_no_immediate_repeats():
    reg = CannedRegistry(rng=random.Random(42))
    for kind in reg.kinds():
        for lang in ("en", "ta", "mix"):
            first = reg.pick(kind, lang)
            second = reg.pick(kind, lang)
            assert first != second

    assert isinstance(pick("ack_think", "mix"), str)


class FakeTTSClient:
    def __init__(self, *, fail_on: str | None = None) -> None:
        self.calls: list[tuple[str, str, str | None]] = []
        self.fail_on = fail_on

    async def synthesize(
        self,
        text: str,
        lang: str = "English",
        emotion: str | None = None,
        voice: str | None = None,
        *,
        turn_id: str = "",
        chunk_id: int = 0,
    ):
        self.calls.append((text, lang, emotion))
        if self.fail_on and self.fail_on in turn_id:
            raise RuntimeError("TTS down")
        yield b"\x01\x00" * 160


async def test_prerender_caches_pcm_and_skips_existing(tmp_path):
    reg = CannedRegistry()
    tts = FakeTTSClient()

    stats1 = await reg.prerender(tts, cache_dir=tmp_path)
    expected_total = len(reg.kinds()) * 3
    assert stats1 == {"rendered": expected_total, "skipped": 0, "failed": 0}
    assert (tmp_path / "ack_think_mix.pcm").exists()
    assert reg.load_cached_pcm("ack_think", "mix", cache_dir=tmp_path) == b"\x01\x00" * 160

    # Second run skips existing files
    tts2 = FakeTTSClient()
    stats2 = await prerender(tts2, cache_dir=tmp_path)
    assert stats2["rendered"] == 0
    assert stats2["skipped"] == expected_total
    assert tts2.calls == []


async def test_prerender_handles_tts_failure_gracefully(tmp_path):
    reg = CannedRegistry()
    tts = FakeTTSClient(fail_on="lag:en")
    stats = await reg.prerender(tts, cache_dir=tmp_path)
    assert stats["failed"] == 1
    assert stats["rendered"] == len(reg.kinds()) * 3 - 1
