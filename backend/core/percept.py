"""Server-side perception state, derived signals, and debounced events (plan §10.1-10.2)."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.api.protocol import (
    FaceBlendshapes,
    PerceptFace,
    PerceptPayload,
    PerceptionMessage,
    PerceptPose,
)

FaceAffectLabel = Literal["neutral", "happy", "sad", "surprised", "tense"]
PerceptEventType = Literal[
    "user_arrived",
    "user_left",
    "yawn",
    "looks_tired",
    "long_focus",
    "slump",
    "stood_up",
    "scene_changed",
]

DEFAULT_EVENT_MIN_INTERVALS_S: dict[str, float] = {
    "user_arrived": 60.0,
    "user_left": 60.0,
    "yawn": 10.0,
    "looks_tired": 300.0,
    "long_focus": 1800.0,
    "slump": 1800.0,
    "stood_up": 60.0,
    "scene_changed": 2.0,
}

# Thresholds from plan §10.2
PRESENT_WINDOW_S = 5.0
PRESENT_MIN_RATIO = 0.60
ATTENTION_MAX_YAW_DEG = 25.0
ATTENTION_MAX_PITCH_DEG = 20.0
YAWN_JAW_OPEN_THRESHOLD = 0.60
YAWN_MIN_DURATION_S = 1.2
YAWN_WINDOW_S = 300.0
PERCLOS_WINDOW_S = 60.0
PERCLOS_EYE_CLOSE_THRESHOLD = 0.70
TIRED_MIN_YAWNS = 2
TIRED_MIN_PERCLOS = 0.25
SMILE_THRESHOLD = 0.50
SLOUCH_THRESHOLD = 0.50
SLOUCH_LONG_MINUTES = 30.0
ABSENCE_EVENT_S = 60.0
LONG_FOCUS_S = 45.0 * 60.0
SCENE_CHANGE_THRESHOLD = 0.35
PERCEPTION_MSG_MIN_INTERVAL_S = 1.0


class FaceAffect(BaseModel):
    model_config = ConfigDict(frozen=True)

    label: FaceAffectLabel
    confidence: float = Field(ge=0.0, le=1.0)


class PerceptEvent(BaseModel):
    model_config = ConfigDict(frozen=True)

    type: PerceptEventType
    t: float
    data: dict[str, Any] = Field(default_factory=dict)


class PerceptSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    present: bool = False
    attention: bool = False
    tired: bool = False
    perclos: float = 0.0
    yawns_5m: int = 0
    smile_ratio: float = 0.0
    face_affect: FaceAffect | None = None
    slouch_minutes: float = 0.0
    slouch_long: bool = False
    stand_up_gap_minutes: float = 0.0
    fps: float = 0.0
    sample_count: int = 0
    camera_on: bool = False
    updated_at: float | None = None


@dataclass(frozen=True, slots=True)
class _TimedSample:
    t: float
    payload: PerceptPayload


def classify_face_affect(bs: FaceBlendshapes) -> FaceAffect:
    """Map face blendshapes to {neutral, happy, sad, surprised, tense} with margin confidence."""
    scores: dict[FaceAffectLabel, float] = {
        "happy": max(0.0, bs.smile - 0.3 * bs.frown),
        "sad": max(0.0, bs.frown + 0.3 * bs.browUp - 0.3 * bs.smile),
        "surprised": max(0.0, 0.5 * bs.browUp + 0.5 * bs.jawOpen - 0.3 * bs.browDown),
        "tense": max(0.0, 0.5 * bs.browDown + 0.3 * bs.squint + 0.2 * bs.frown),
        "neutral": 0.35,
    }
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    top_label, top_score = ranked[0]
    second_score = ranked[1][1]
    confidence = max(0.0, min(1.0, top_score - second_score))
    return FaceAffect(label=top_label, confidence=round(confidence, 4))


def compute_present(samples_5s: Sequence[_TimedSample]) -> bool:
    """True when face or pose is present in >= 60% of the 5 s window."""
    if not samples_5s:
        return False
    present_count = sum(
        1 for s in samples_5s if s.payload.face is not None or s.payload.pose is not None
    )
    return (present_count / len(samples_5s)) >= PRESENT_MIN_RATIO


def compute_attention(present: bool, face: PerceptFace | None) -> bool:
    """True when present and head pose is within attention cone."""
    if not present or face is None:
        return False
    return (
        abs(face.yaw) < ATTENTION_MAX_YAW_DEG
        and abs(face.pitch) < ATTENTION_MAX_PITCH_DEG
    )


def compute_perclos(samples_60s: Sequence[_TimedSample]) -> float:
    """Fraction of samples with face in the last 60 s where eyeClose > 0.7."""
    face_samples = [s for s in samples_60s if s.payload.face is not None]
    if not face_samples:
        return 0.0
    closed = sum(
        1
        for s in face_samples
        if s.payload.face is not None
        and s.payload.face.bs.eyeClose > PERCLOS_EYE_CLOSE_THRESHOLD
    )
    return closed / len(face_samples)


def compute_smile_ratio(samples_60s: Sequence[_TimedSample]) -> float:
    """Mean(smile > 0.5) over samples with face in the 60 s window."""
    face_samples = [s for s in samples_60s if s.payload.face is not None]
    if not face_samples:
        return 0.0
    smiling = sum(
        1
        for s in face_samples
        if s.payload.face is not None and s.payload.face.bs.smile > SMILE_THRESHOLD
    )
    return smiling / len(face_samples)


class PerceptState:
    """Rolling perception state with derived signals, debounced events, and <now> lines."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        event_min_intervals: dict[str, float] | None = None,
    ) -> None:
        self._clock = clock
        self._event_min_intervals = {
            **DEFAULT_EVENT_MIN_INTERVALS_S,
            **(event_min_intervals or {}),
        }

        now = self._clock()
        self._session_start: float = now
        self._camera_on: bool = False

        self._samples_5s: deque[_TimedSample] = deque()
        self._samples_60s: deque[_TimedSample] = deque()
        self._yawn_timestamps: deque[float] = deque()

        self._latest_sample: _TimedSample | None = None
        self._total_samples: int = 0

        self._present: bool = False
        self._absent_since: float | None = now
        self._present_since: float | None = None
        self._user_left_emitted: bool = False

        self._jaw_open_since: float | None = None
        self._yawn_emitted_for_open: bool = False

        self._slouch_since: float | None = None
        self._last_standing_at: float | None = now
        self._was_standing: bool | None = None

        self._focus_since: float | None = None
        self._last_talk_at: float | None = None

        self._last_event_at: dict[str, float] = {}
        self._last_perception_msg_at: float | None = None
        self._recent_cues: deque[tuple[float, str]] = deque()

    def set_camera(self, on: bool) -> None:
        """Update camera state. Turning off clears transient active timers."""
        self._camera_on = on
        if not on:
            now = self._clock()
            self._samples_5s.clear()
            self._samples_60s.clear()
            self._present = False
            self._present_since = None
            self._absent_since = now
            self._jaw_open_since = None
            self._yawn_emitted_for_open = False
            self._slouch_since = None
            self._focus_since = None

    def on_user_speech(self, at: float | None = None) -> None:
        """Record that the user spoke (resets no-talk long_focus timer)."""
        now = self._clock() if at is None else at
        self._last_talk_at = now
        if self._focus_since is not None:
            self._focus_since = now

    def _prune(self, now: float) -> None:
        cutoff_5s = now - PRESENT_WINDOW_S
        while self._samples_5s and self._samples_5s[0].t < cutoff_5s:
            self._samples_5s.popleft()

        cutoff_60s = now - PERCLOS_WINDOW_S
        while self._samples_60s and self._samples_60s[0].t < cutoff_60s:
            self._samples_60s.popleft()

        cutoff_5m = now - YAWN_WINDOW_S
        while self._yawn_timestamps and self._yawn_timestamps[0] < cutoff_5m:
            self._yawn_timestamps.popleft()

        cutoff_cues = now - 5.0
        while self._recent_cues and self._recent_cues[0][0] < cutoff_cues:
            self._recent_cues.popleft()

    def _can_emit(self, event_type: PerceptEventType, now: float) -> bool:
        min_gap = self._event_min_intervals.get(event_type, 0.0)
        last = self._last_event_at.get(event_type)
        if last is not None and (now - last) < min_gap:
            return False
        return True

    def _emit(
        self,
        events: list[PerceptEvent],
        event_type: PerceptEventType,
        now: float,
        data: dict[str, Any] | None = None,
    ) -> None:
        if not self._can_emit(event_type, now):
            return
        self._last_event_at[event_type] = now
        self._recent_cues.append((now, event_type))
        events.append(PerceptEvent(type=event_type, t=now, data=data or {}))

    def _update_presence(self, now: float, events: list[PerceptEvent]) -> None:
        new_present = compute_present(self._samples_5s)
        if new_present and not self._present:
            absent_duration = (
                (now - self._absent_since) if self._absent_since is not None else 0.0
            )
            self._present = True
            self._present_since = now
            self._user_left_emitted = False
            if absent_duration >= ABSENCE_EVENT_S:
                self._emit(
                    events,
                    "user_arrived",
                    now,
                    {"absent_s": round(absent_duration, 1)},
                )
            self._absent_since = None
        elif not new_present:
            if self._present:
                self._present = False
                self._present_since = None
                self._absent_since = now
                self._focus_since = None
                self._slouch_since = None
            elif (
                not self._user_left_emitted
                and self._absent_since is not None
                and (now - self._absent_since) >= ABSENCE_EVENT_S
            ):
                self._user_left_emitted = True
                self._emit(
                    events,
                    "user_left",
                    now,
                    {"absent_s": round(now - self._absent_since, 1)},
                )

    def update(self, payload: PerceptPayload | dict[str, Any]) -> list[PerceptEvent]:
        """Ingest one `percept` payload, update rolling windows, return debounced events."""
        parsed = (
            payload
            if isinstance(payload, PerceptPayload)
            else PerceptPayload.model_validate(payload)
        )
        now = self._clock()
        self._camera_on = True
        sample = _TimedSample(t=now, payload=parsed)
        self._samples_5s.append(sample)
        self._samples_60s.append(sample)
        self._latest_sample = sample
        self._total_samples += 1
        self._prune(now)

        events: list[PerceptEvent] = []
        self._update_presence(now, events)

        # Yawn tracking (jawOpen > 0.6 for >= 1.2 s)
        face = parsed.face
        if face is not None and face.bs.jawOpen > YAWN_JAW_OPEN_THRESHOLD:
            if self._jaw_open_since is None:
                self._jaw_open_since = now
                self._yawn_emitted_for_open = False
            elif (
                not self._yawn_emitted_for_open
                and (now - self._jaw_open_since) >= YAWN_MIN_DURATION_S
            ):
                self._yawn_emitted_for_open = True
                self._yawn_timestamps.append(now)
                self._emit(events, "yawn", now, {"yawns_5m": len(self._yawn_timestamps)})
        else:
            self._jaw_open_since = None
            self._yawn_emitted_for_open = False

        # Tiredness check
        perclos = compute_perclos(self._samples_60s)
        yawns_5m = len(self._yawn_timestamps)
        tired = yawns_5m >= TIRED_MIN_YAWNS or perclos > TIRED_MIN_PERCLOS
        if tired:
            self._emit(
                events,
                "looks_tired",
                now,
                {"yawns_5m": yawns_5m, "perclos": round(perclos, 3)},
            )

        # Attention / long_focus tracking
        attention = compute_attention(self._present, face)
        if attention:
            if self._focus_since is None:
                self._focus_since = now
            elif (now - self._focus_since) >= LONG_FOCUS_S:
                self._emit(
                    events,
                    "long_focus",
                    now,
                    {"minutes": round((now - self._focus_since) / 60.0, 1)},
                )
        else:
            self._focus_since = None

        # Pose: slouch & stand-up tracking
        pose: PerceptPose | None = parsed.pose
        if pose is not None:
            if pose.slouch > SLOUCH_THRESHOLD:
                if self._slouch_since is None:
                    self._slouch_since = now
                slouch_min = (now - self._slouch_since) / 60.0
                if slouch_min >= SLOUCH_LONG_MINUTES:
                    self._emit(
                        events,
                        "slump",
                        now,
                        {"slouch_minutes": round(slouch_min, 1)},
                    )
            else:
                self._slouch_since = None

            if pose.standing:
                if self._was_standing is False:
                    self._emit(events, "stood_up", now)
                self._last_standing_at = now
            self._was_standing = pose.standing

        # Scene change
        if parsed.sceneChange > SCENE_CHANGE_THRESHOLD:
            self._emit(
                events,
                "scene_changed",
                now,
                {"score": round(parsed.sceneChange, 3)},
            )

        return events

    def tick(self) -> list[PerceptEvent]:
        """Advance time without a new sample (detects user_left after absence)."""
        now = self._clock()
        self._prune(now)
        events: list[PerceptEvent] = []
        if self._camera_on:
            self._update_presence(now, events)
        return events

    def snapshot(self) -> PerceptSnapshot:
        """Return current derived signals for REST/HUD."""
        now = self._clock()
        self._prune(now)

        latest_face = self._latest_sample.payload.face if self._latest_sample else None
        present = compute_present(self._samples_5s) if self._camera_on else False
        attention = compute_attention(present, latest_face)
        perclos = compute_perclos(self._samples_60s)
        yawns_5m = len(self._yawn_timestamps)
        tired = yawns_5m >= TIRED_MIN_YAWNS or perclos > TIRED_MIN_PERCLOS
        smile_ratio = compute_smile_ratio(self._samples_60s)
        face_affect = (
            classify_face_affect(latest_face.bs) if latest_face is not None else None
        )
        slouch_minutes = (
            (now - self._slouch_since) / 60.0 if self._slouch_since is not None else 0.0
        )
        stand_up_ref = (
            self._last_standing_at
            if self._last_standing_at is not None
            else self._session_start
        )
        stand_up_gap_minutes = max(0.0, (now - stand_up_ref) / 60.0)
        fps = self._latest_sample.payload.quality.fps if self._latest_sample else 0.0

        return PerceptSnapshot(
            present=present,
            attention=attention,
            tired=tired,
            perclos=round(perclos, 4),
            yawns_5m=yawns_5m,
            smile_ratio=round(smile_ratio, 4),
            face_affect=face_affect,
            slouch_minutes=round(slouch_minutes, 2),
            slouch_long=slouch_minutes >= SLOUCH_LONG_MINUTES,
            stand_up_gap_minutes=round(stand_up_gap_minutes, 2),
            fps=fps,
            sample_count=self._total_samples,
            camera_on=self._camera_on,
            updated_at=self._latest_sample.t if self._latest_sample else None,
        )

    def perception_minutes(self) -> list[str]:
        """Format concise perception lines for the `<now>` prompt block."""
        if not self._camera_on or self._latest_sample is None:
            return []

        snap = self.snapshot()
        lines: list[str] = []

        if snap.present:
            if snap.tired:
                lines.append(
                    f"face: tired (yawns {snap.yawns_5m}/5min, PERCLOS {snap.perclos:.2f})"
                )
            elif snap.face_affect is not None:
                lines.append(
                    f"face: {snap.face_affect.label} ({snap.face_affect.confidence:.2f}), "
                    f"PERCLOS {snap.perclos:.2f}"
                )
        else:
            lines.append("face: away")

        body_parts: list[str] = []
        if snap.slouch_minutes >= 5.0:
            body_parts.append(f"slouched ~{int(round(snap.slouch_minutes))} min")
        if snap.stand_up_gap_minutes >= 30.0:
            body_parts.append(
                f"no stand-up for ~{int(round(snap.stand_up_gap_minutes))} min"
            )
        if body_parts:
            lines.append("body: " + ", ".join(body_parts))

        return lines

    def to_perception_message(self) -> PerceptionMessage | None:
        """Build a server `perception` message, throttled to <= 1 Hz."""
        now = self._clock()
        if (
            self._last_perception_msg_at is not None
            and (now - self._last_perception_msg_at) < PERCEPTION_MSG_MIN_INTERVAL_S
        ):
            return None

        self._last_perception_msg_at = now
        snap = self.snapshot()
        cues = sorted({cue for _, cue in self._recent_cues}) or None
        return PerceptionMessage(
            present=snap.present,
            attention=snap.attention,
            tired=snap.tired,
            face_affect=snap.face_affect.label if snap.face_affect else None,
            cues=cues,
        )
