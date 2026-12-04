"""PAD mood state (pleasure/arousal/dominance) with decay and TTS/[mood:x] mappings (plan §12)."""

from __future__ import annotations

from pydantic import BaseModel, Field

BASELINE_P = 0.3
BASELINE_A = 0.1
BASELINE_D = 0.1
DEFAULT_HALF_LIFE_S = 600.0  # 10 minutes

# Approximate (valence, arousal) for canonical voice/face affect labels
AFFECT_LABEL_VA: dict[str, tuple[float, float]] = {
    "neutral": (0.0, 0.0),
    "calm": (0.1, -0.2),
    "happy": (0.8, 0.6),
    "happiness": (0.8, 0.6),
    "excited": (0.7, 0.8),
    "sad": (-0.7, -0.2),
    "sadness": (-0.7, -0.2),
    "tired": (-0.2, -0.5),
    "angry": (-0.6, 0.7),
    "anger": (-0.6, 0.7),
    "fearful": (-0.5, 0.6),
    "fear": (-0.5, 0.6),
    "surprised": (0.2, 0.7),
    "surprise": (0.2, 0.7),
    "disgusted": (-0.6, 0.3),
    "contempt": (-0.4, 0.2),
}

# [mood:x] tag -> (TTS emotion string, reply_mood_valence)
MOOD_TAG_MAP: dict[str, tuple[str, float]] = {
    "happy": ("happy", 0.5),
    "sad": ("sad", -0.5),
    "surprised": ("surprised", 0.2),
    "calm": ("calm", 0.1),
}


def _clamp(value: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, float(value)))


def affect_to_va(label: str | None) -> tuple[float, float]:
    """Map a voice/face affect label to (valence, arousal)."""
    if not label:
        return (0.0, 0.0)
    return AFFECT_LABEL_VA.get(label.strip().lower(), (0.0, 0.0))


def tag_to_tts_emotion(mood_tag: str | None) -> str | None:
    """Map a `[mood:x]` tag value to a TTS emotion string."""
    if not mood_tag:
        return None
    entry = MOOD_TAG_MAP.get(mood_tag.strip().lower())
    return entry[0] if entry is not None else None


class PADMood(BaseModel):
    """Lyra's internal Pleasure-Arousal-Dominance mood state in [-1, 1]."""

    p: float = Field(default=BASELINE_P, ge=-1.0, le=1.0)
    a: float = Field(default=BASELINE_A, ge=-1.0, le=1.0)
    d: float = Field(default=BASELINE_D, ge=-1.0, le=1.0)
    half_life_s: float = Field(default=DEFAULT_HALF_LIFE_S, gt=0.0)

    def decay(self, elapsed_s: float) -> PADMood:
        """Decay P, A, D exponentially toward baseline (0.3, 0.1, 0.1)."""
        if elapsed_s <= 0:
            return self
        factor = 0.5 ** (elapsed_s / self.half_life_s)
        self.p = _clamp(BASELINE_P + (self.p - BASELINE_P) * factor)
        self.a = _clamp(BASELINE_A + (self.a - BASELINE_A) * factor)
        self.d = _clamp(BASELINE_D + (self.d - BASELINE_D) * factor)
        return self

    def update(
        self,
        *,
        user_valence: float = 0.0,
        user_arousal: float = 0.0,
        reply_mood_tag: str | None = None,
        reply_mood_valence: float | None = None,
        elapsed_s: float = 0.0,
    ) -> PADMood:
        """Decay for elapsed_s, then apply turn affect update per plan §12."""
        if elapsed_s > 0:
            self.decay(elapsed_s)

        if reply_mood_valence is None and reply_mood_tag is not None:
            entry = MOOD_TAG_MAP.get(reply_mood_tag.strip().lower())
            reply_val = entry[1] if entry is not None else 0.0
        else:
            reply_val = reply_mood_valence or 0.0

        self.p = _clamp(self.p + 0.3 * user_valence + 0.2 * reply_val)
        self.a = _clamp(self.a + 0.3 * user_arousal)
        return self

    def update_from_labels(
        self,
        *,
        voice_label: str | None = None,
        face_label: str | None = None,
        reply_mood_tag: str | None = None,
        elapsed_s: float = 0.0,
    ) -> PADMood:
        """Convenience update from voice and/or face affect labels."""
        signals = [affect_to_va(lbl) for lbl in (voice_label, face_label) if lbl]
        if signals:
            u_val = sum(v for v, _ in signals) / len(signals)
            u_aro = sum(a for _, a in signals) / len(signals)
        else:
            u_val, u_aro = 0.0, 0.0
        return self.update(
            user_valence=u_val,
            user_arousal=u_aro,
            reply_mood_tag=reply_mood_tag,
            elapsed_s=elapsed_s,
        )

    def default_tts_emotion(self) -> str | None:
        """Map PAD state to default TTS emotion when reply has no `[mood:x]` tag."""
        if self.p > 0.45 and self.a > 0.35:
            return "happy"
        if self.p < -0.3:
            return "sad"
        return None

    def resolve_tts_emotion(
        self,
        *,
        mood_tag: str | None = None,
        previous_emotion: str | None = None,
    ) -> str | None:
        """Resolve TTS emotion: `[mood:x]` tag > PAD threshold > carry over previous."""
        tagged = tag_to_tts_emotion(mood_tag)
        if tagged is not None:
            return tagged
        pad_emotion = self.default_tts_emotion()
        if pad_emotion is not None:
            return pad_emotion
        return previous_emotion

    def format_for_now(self) -> str:
        """Format `lyra_mood` line for the `<now>` block (plan §7.3)."""
        return f"lyra_mood: P{self.p:.1f} A{self.a:.1f} D{self.d:.1f}"
