"""Canned-line registry and PCM cache for outage/ack/crisis responses (plan §16.3)."""

from __future__ import annotations

import inspect
import random
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from backend.core.lang import LangCode

DEFAULT_VOICE_CACHE_DIR = Path("data/voice_cache")

CANNED_LINES: dict[str, dict[LangCode, tuple[str, ...]]] = {
    "ack_think": {
        "en": (
            "Hmm, wait, let me think for a second.",
            "Hold on, let me think through that.",
        ),
        "ta": (
            "ம்ம், ஒரு நிமிஷம் யோசிக்கிறேன்.",
            "கொஞ்சம் இருங்க, யோசிச்சு சொல்றேன்.",
        ),
        "mix": (
            "ம்ம், ஒரு நிமிஷம், think பண்றேன்.",
            "Wait பண்ணுங்க, கொஞ்சம் யோசிச்சு சொல்றேன்.",
        ),
    },
    "lag": {
        "en": (
            "Give me a second, my brain is lagging a bit.",
            "Hang on, taking a moment to catch up.",
        ),
        "ta": (
            "ஒரு நிமிஷம், கொஞ்சம் slow ஆகுது.",
            "கொஞ்சம் பொறுங்க, இப்போ வந்திடுறேன்.",
        ),
        "mix": (
            "ஒரு நிமிஷம், brain கொஞ்சம் lag ஆகுது.",
            "Hang on, கொஞ்சம் slow ஆ இருக்கு, இப்போ வரேன்.",
        ),
    },
    "down": {
        "en": (
            "My brain is offline right now, type to me for a bit.",
            "I can't think straight right now, drop me a text instead.",
        ),
        "ta": (
            "இப்போ என் brain வேலை செய்யல, கொஞ்சம் type பண்ணுங்க.",
            "இப்போ connect ஆகல, மெசேஜ் பண்ணுங்க.",
        ),
        "mix": (
            "இப்போ brain offline ஆ இருக்கு, கொஞ்சம் type பண்ணுங்க.",
            "Connection வரல, text பண்ணுங்க கொஞ்ச நேரம்.",
        ),
    },
    "didnt_catch": {
        "en": (
            "Sorry, I didn't catch that. Say it again?",
            "Missed that, could you repeat it?",
        ),
        "ta": (
            "மன்னிச்சிடுங்க, சரியா கேக்கல. மறுபடியும் சொல்லுங்க?",
            "என்ன சொன்னீங்கன்னு புரியல, இன்னொரு தடவை சொல்லுங்க.",
        ),
        "mix": (
            "சரி, சரியா கேக்கல, மறுபடியும் சொல்லுங்க?",
            "Miss பண்ணிட்டேன், இன்னொரு தடவை சொல்லுங்க?",
        ),
    },
    "cant_see": {
        "en": (
            "I can't see right now, the camera isn't coming through.",
            "Camera's off or dark on my end, what are you looking at?",
        ),
        "ta": (
            "இப்போ எனக்கு camera தெரியல.",
            "Camera வரல, என்ன நடக்குதுன்னு சொல்லுங்க.",
        ),
        "mix": (
            "இப்போ camera தெரியல, என்னன்னு சொல்லுங்க.",
            "Camera feed வரல, நீங்களே சொல்லுங்க.",
        ),
    },
    "voice_tired": {
        "en": (
            "My voice is acting up, I'll type for a bit.",
            "Voice is taking a break, I'll reply in text for now.",
        ),
        "ta": (
            "என் குரல் கொஞ்சம் சரியில்ல, கொஞ்ச நேரம் type பண்றேன்.",
            "இப்போ பேச முடியல, text பண்றேன்.",
        ),
        "mix": (
            "என் voice கொஞ்சம் acting up, கொஞ்ச நேரம் type பண்றேன்.",
            "Voice வரல, இப்போ text லயே பேசுறேன்.",
        ),
    },
    "not_sure": {
        "en": (
            "I'm not sure how to say that right now.",
            "Honestly not sure on that one, ask me differently?",
        ),
        "ta": (
            "அதை எப்படி சொல்றதுன்னு தெரியல.",
            "எனக்கு சரியா தெரியல, வேற மாதிரி கேளுங்க.",
        ),
        "mix": (
            "அதை எப்படி சொல்றதுன்னு sure ஆ தெரியல.",
            "Not sure இதுல, கொஞ்சம் வேற மாதிரி கேளுங்க.",
        ),
    },
    "crisis_support": {
        "en": (
            "Hey, I'm right here with you. Please call Tele-MANAS at 14416 or reach out to someone close to you right now.",
            "I'm staying right here with you. Please reach out to someone you trust or call Tele-MANAS on 14416.",
        ),
        "ta": (
            "நான் உங்க கூடவே இருக்கேன். தயவுசெய்து Tele-MANAS 14416 க்கு கால் பண்ணுங்க, இல்லனா உங்களுக்கு நெருக்கமானவங்க கிட்ட பேசுங்க.",
            "நீங்க தனியா இல்ல, நான் இங்க இருக்கேன். உடனே Tele-MANAS 14416 க்கு கால் பண்ணுங்க அல்லது நம்பிக்கையானவங்க கிட்ட பேசுங்க.",
        ),
        "mix": (
            "நான் உங்க கூடவே இருக்கேன். Please Tele-MANAS 14416 க்கு call பண்ணுங்க, இல்லனா close ஆனவங்க கிட்ட பேசுங்க.",
            "நான் இங்க தான் இருக்கேன். தயவுசெய்து Tele-MANAS 14416 க்கு call பண்ணுங்க, அல்லது யாராவது close கிட்ட பேசுங்க.",
        ),
    },
}


@runtime_checkable
class TTSClientLike(Protocol):
    """Minimal TTS interface for pre-rendering canned lines."""

    def synthesize(
        self,
        text: str,
        lang: str = "English",
        emotion: str | None = None,
        voice: str | None = None,
        *,
        turn_id: str = "",
        chunk_id: int = 0,
    ) -> AsyncIterator[bytes] | Any: ...


class CannedRegistry:
    """Registry of Chennai-style EN/TA/Tanglish canned lines with no-repeat picking and PCM cache."""

    def __init__(
        self,
        lines: dict[str, dict[LangCode, tuple[str, ...]]] | None = None,
        *,
        rng: random.Random | None = None,
    ) -> None:
        self._lines = lines or CANNED_LINES
        self._rng = rng or random.Random()
        self._last_picked: dict[tuple[str, LangCode], str] = {}

    def kinds(self) -> tuple[str, ...]:
        return tuple(self._lines.keys())

    def pick(self, kind: str, lang: LangCode = "en") -> str:
        """Pick a canned line for `(kind, lang)` without immediate repeats."""
        by_lang = self._lines.get(kind)
        if by_lang is None:
            raise KeyError(f"Unknown canned line kind: {kind}")
        variants = by_lang.get(lang) or by_lang.get("en")
        if not variants:
            raise KeyError(f"No variants for canned line ({kind}, {lang})")

        key = (kind, lang)
        last = self._last_picked.get(key)
        candidates = [v for v in variants if v != last] if len(variants) > 1 else list(variants)
        choice = self._rng.choice(candidates)
        self._last_picked[key] = choice
        return choice

    def cache_path(
        self,
        kind: str,
        lang: LangCode,
        *,
        cache_dir: Path = DEFAULT_VOICE_CACHE_DIR,
    ) -> Path:
        return cache_dir / f"{kind}_{lang}.pcm"

    def load_cached_pcm(
        self,
        kind: str,
        lang: LangCode,
        *,
        cache_dir: Path = DEFAULT_VOICE_CACHE_DIR,
    ) -> bytes | None:
        path = self.cache_path(kind, lang, cache_dir=cache_dir)
        if not path.exists():
            return None
        return path.read_bytes()

    async def prerender(
        self,
        tts_client: TTSClientLike,
        *,
        cache_dir: Path = DEFAULT_VOICE_CACHE_DIR,
        overwrite: bool = False,
    ) -> dict[str, int]:
        """Pre-render primary canned lines to `cache_dir/<kind>_<lang>.pcm`."""
        cache_dir.mkdir(parents=True, exist_ok=True)
        stats = {"rendered": 0, "skipped": 0, "failed": 0}

        for kind, by_lang in self._lines.items():
            for lang, variants in by_lang.items():
                if not variants:
                    continue
                target = self.cache_path(kind, lang, cache_dir=cache_dir)
                if target.exists() and not overwrite:
                    stats["skipped"] += 1
                    continue

                tts_lang = "Tamil" if lang in ("ta", "mix") else "English"
                emotion = "calm" if kind == "crisis_support" else None
                try:
                    pcm = await _collect_tts_bytes(
                        tts_client.synthesize(
                            variants[0],
                            lang=tts_lang,
                            emotion=emotion,
                            turn_id=f"canned:{kind}:{lang}",
                        )
                    )
                    if pcm:
                        target.write_bytes(pcm)
                        stats["rendered"] += 1
                    else:
                        stats["failed"] += 1
                except Exception:
                    stats["failed"] += 1
        return stats


async def _collect_tts_bytes(result: Any) -> bytes:
    if inspect.isawaitable(result):
        result = await result
    if isinstance(result, (bytes, bytearray)):
        return bytes(result)
    chunks: list[bytes] = []
    async for chunk in result:
        chunks.append(chunk)
    return b"".join(chunks)


_default_registry = CannedRegistry()


def pick(kind: str, lang: LangCode = "en") -> str:
    """Module-level convenience wrapper for `CannedRegistry.pick`."""
    return _default_registry.pick(kind, lang)


async def prerender(
    tts_client: TTSClientLike,
    *,
    cache_dir: Path = DEFAULT_VOICE_CACHE_DIR,
    overwrite: bool = False,
) -> dict[str, int]:
    """Module-level convenience wrapper for `CannedRegistry.prerender`."""
    return await _default_registry.prerender(
        tts_client, cache_dir=cache_dir, overwrite=overwrite
    )
