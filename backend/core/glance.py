"""Glance stage contract, SceneNote schema, policy, keyframe validation, and E17 state."""

from __future__ import annotations

import io
import logging
import time
from collections.abc import Callable, Sequence
from typing import Literal, Protocol, runtime_checkable

from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, ConfigDict, Field

from backend.core.percept import PerceptEvent
from backend.core.resilience import Deadline, DeadlineExceeded

logger = logging.getLogger(__name__)

MAX_KEYFRAME_PX = 640
MAX_KEYFRAME_BYTES = 200 * 1024  # 200 KiB
DEFAULT_GLANCE_DEADLINE_S = 2.5

GlanceTriggerReason = Literal["user_arrived", "scene_changed", "idle_refresh", "look"]


class KeyframeValidationError(ValueError):
    """Raised when a keyframe violates size, format, or dimension constraints."""


class SceneExpressions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    face: str = "unclear"
    gaze: str = "unknown"
    posture: str = "unknown"


class SceneNote(BaseModel):
    """Structured scene observation from GlanceStage (plan §7.5)."""

    model_config = ConfigDict(extra="forbid")

    scene: str
    activity: str
    objects: list[str] = Field(default_factory=list)
    person_present: bool
    expressions: SceneExpressions
    changes: str = ""

    def format_for_now(self, age_s: float) -> str:
        """Format SceneNote with its age for the `<now>` prompt block (plan §7.3)."""
        age_str = f"{int(round(max(0.0, age_s)))}s ago"
        parts = [self.scene, self.activity]
        if self.objects:
            parts.append(", ".join(self.objects[:5]))
        summary = ", ".join(p for p in parts if p)
        return f"sees({age_str}): {summary}"


@runtime_checkable
class GlanceStage(Protocol):
    """Async scene-understanding interface (local VLM or multimodal brain)."""

    async def glance(
        self, jpeg_bytes: bytes, previous: SceneNote | None = None
    ) -> SceneNote: ...

    async def ask(self, jpeg_bytes: bytes, question: str) -> str: ...


def validate_keyframe(
    jpeg_bytes: bytes,
    *,
    max_px: int = MAX_KEYFRAME_PX,
    max_bytes: int = MAX_KEYFRAME_BYTES,
) -> tuple[int, int]:
    """Validate JPEG keyframe in RAM only (<= 640 px long edge, <= 200 KiB).

    Returns (width, height). Never writes to disk or logs image bytes.
    """
    if not jpeg_bytes:
        raise KeyframeValidationError("Keyframe is empty")
    if len(jpeg_bytes) > max_bytes:
        raise KeyframeValidationError(
            f"Keyframe size {len(jpeg_bytes)} bytes exceeds cap of {max_bytes} bytes"
        )
    if not jpeg_bytes.startswith(b"\xff\xd8"):
        raise KeyframeValidationError("Keyframe is not a valid JPEG (missing SOI marker)")

    try:
        with Image.open(io.BytesIO(jpeg_bytes)) as img:
            if img.format != "JPEG":
                raise KeyframeValidationError(f"Expected JPEG image, got {img.format}")
            width, height = img.size
    except KeyframeValidationError:
        raise
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise KeyframeValidationError(f"Invalid JPEG image: {exc}") from exc

    if max(width, height) > max_px:
        raise KeyframeValidationError(
            f"Keyframe dimensions {width}x{height} exceed max {max_px}px"
        )
    return width, height


class GlancePolicy:
    """Decides when a periodic or event-triggered glance should fire (plan §6.6)."""

    def __init__(
        self,
        *,
        min_interval_s: float = 2.0,
        idle_interval_s: float = 120.0,
        speech_guard_s: float = 1.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.min_interval_s = min_interval_s
        self.idle_interval_s = idle_interval_s
        self.speech_guard_s = speech_guard_s
        self._clock = clock
        self._last_glance_at: float | None = None

    @property
    def last_glance_at(self) -> float | None:
        return self._last_glance_at

    def record_glance(self, at: float | None = None) -> None:
        self._last_glance_at = self._clock() if at is None else at

    def should_glance(
        self,
        *,
        camera_on: bool,
        events: Sequence[PerceptEvent] = (),
        is_user_speaking: bool = False,
        speech_started_at: float | None = None,
        now: float | None = None,
    ) -> GlanceTriggerReason | None:
        """Return a trigger reason if a glance should run now, else None."""
        if not camera_on:
            return None

        t = self._clock() if now is None else now

        # Never during the first second of user speech
        if is_user_speaking and speech_started_at is not None:
            if 0.0 <= (t - speech_started_at) < self.speech_guard_s:
                return None

        # Enforce minimum cadence
        if self._last_glance_at is not None:
            elapsed = t - self._last_glance_at
            if elapsed < self.min_interval_s:
                return None

        event_types = {e.type for e in events}
        if "user_arrived" in event_types:
            return "user_arrived"
        if "scene_changed" in event_types:
            return "scene_changed"

        if self._last_glance_at is None or (t - self._last_glance_at) >= self.idle_interval_s:
            return "idle_refresh"

        return None


class SceneNoteTracker:
    """Holds the latest SceneNote in RAM with age tracking and E17 fallback."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        deadline_s: float = DEFAULT_GLANCE_DEADLINE_S,
    ) -> None:
        self._clock = clock
        self._deadline_s = deadline_s
        self._last_note: SceneNote | None = None
        self._last_note_at: float | None = None

    @property
    def last_note(self) -> SceneNote | None:
        return self._last_note

    def age_s(self, now: float | None = None) -> float | None:
        if self._last_note_at is None:
            return None
        t = self._clock() if now is None else now
        return max(0.0, t - self._last_note_at)

    def format_for_now(self, now: float | None = None) -> str | None:
        if self._last_note is None or self._last_note_at is None:
            return None
        age = self.age_s(now)
        assert age is not None
        return self._last_note.format_for_now(age)

    async def run_glance(
        self,
        stage: GlanceStage,
        jpeg_bytes: bytes,
    ) -> SceneNote | None:
        """Validate keyframe, call GlanceStage with deadline, keep last note on E17."""
        try:
            validate_keyframe(jpeg_bytes)
            async with Deadline(self._deadline_s, stage="glance"):
                note = await stage.glance(jpeg_bytes, self._last_note)
        except (KeyframeValidationError, DeadlineExceeded, Exception) as exc:
            logger.warning("Glance failed (%s); keeping previous SceneNote", type(exc).__name__)
            return self._last_note

        self._last_note = note
        self._last_note_at = self._clock()
        return note
