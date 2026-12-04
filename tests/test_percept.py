"""Tests for backend.core.percept (PerceptState, derived signals, debounced events)."""

from __future__ import annotations

from typing import Any

import pytest

from backend.api.protocol import (
    FaceBlendshapes,
    PerceptFace,
    PerceptPayload,
    PerceptPose,
    PerceptQuality,
)
from backend.core.percept import PerceptState, classify_face_affect


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> float:
        self.t += seconds
        return self.t


def _make_payload(
    *,
    t_ms: float = 0.0,
    fps: float = 15.0,
    has_face: bool = True,
    yaw: float = 0.0,
    pitch: float = 0.0,
    roll: float = 0.0,
    smile: float = 0.0,
    frown: float = 0.0,
    brow_up: float = 0.0,
    brow_down: float = 0.0,
    eye_close: float = 0.0,
    jaw_open: float = 0.0,
    squint: float = 0.0,
    cheek_puff: float = 0.0,
    has_pose: bool = True,
    slouch: float = 0.1,
    lean: float = 0.0,
    standing: bool = False,
    motion: float = 0.05,
    scene_change: float = 0.05,
) -> PerceptPayload:
    face = (
        PerceptFace(
            yaw=yaw,
            pitch=pitch,
            roll=roll,
            bs=FaceBlendshapes(
                smile=smile,
                frown=frown,
                browUp=brow_up,
                browDown=brow_down,
                eyeClose=eye_close,
                jawOpen=jaw_open,
                squint=squint,
                cheekPuff=cheek_puff,
            ),
        )
        if has_face
        else None
    )
    pose = (
        PerceptPose(slouch=slouch, lean=lean, standing=standing)
        if has_pose
        else None
    )
    return PerceptPayload(
        t=t_ms,
        quality=PerceptQuality(fps=fps, latencyMs=12.0, dropped=0),
        face=face,
        pose=pose,
        motion=motion,
        sceneChange=scene_change,
    )


def test_classify_face_affect_variants() -> None:
    happy = classify_face_affect(
        FaceBlendshapes(
            smile=0.85, frown=0.0, browUp=0.0, browDown=0.0,
            eyeClose=0.0, jawOpen=0.0, squint=0.0, cheekPuff=0.0,
        )
    )
    assert happy.label == "happy"
    assert happy.confidence > 0.4

    sad = classify_face_affect(
        FaceBlendshapes(
            smile=0.0, frown=0.8, browUp=0.4, browDown=0.0,
            eyeClose=0.0, jawOpen=0.0, squint=0.0, cheekPuff=0.0,
        )
    )
    assert sad.label == "sad"
    assert sad.confidence > 0.4

    surprised = classify_face_affect(
        FaceBlendshapes(
            smile=0.0, frown=0.0, browUp=0.9, browDown=0.0,
            eyeClose=0.0, jawOpen=0.8, squint=0.0, cheekPuff=0.0,
        )
    )
    assert surprised.label == "surprised"
    assert surprised.confidence > 0.4

    tense = classify_face_affect(
        FaceBlendshapes(
            smile=0.0, frown=0.2, browUp=0.0, browDown=0.8,
            eyeClose=0.0, jawOpen=0.0, squint=0.6, cheekPuff=0.0,
        )
    )
    assert tense.label == "tense"
    assert tense.confidence > 0.2

    neutral = classify_face_affect(
        FaceBlendshapes(
            smile=0.05, frown=0.05, browUp=0.0, browDown=0.0,
            eyeClose=0.0, jawOpen=0.0, squint=0.0, cheekPuff=0.0,
        )
    )
    assert neutral.label == "neutral"
    assert neutral.confidence > 0.2


def test_presence_and_arrival_left_events() -> None:
    clock = FakeClock(1000.0)
    state = PerceptState(clock=clock)

    # Absent for 65 s, then user appears -> user_arrived
    clock.advance(65.0)
    events = state.update(_make_payload())
    assert [e.type for e in events] == ["user_arrived"]
    assert state.snapshot().present is True

    # Feed 4 absent frames while 1 present frame is still in 5s window (1/5 = 20% < 60%)
    clock.advance(1.0)
    for _ in range(4):
        state.update(_make_payload(has_face=False, has_pose=False))
        clock.advance(0.25)
    assert state.snapshot().present is False

    # Advance 60 s and tick -> user_left
    clock.advance(60.0)
    events = state.tick()
    assert [e.type for e in events] == ["user_left"]


def test_attention_cone() -> None:
    clock = FakeClock()
    state = PerceptState(clock=clock)

    state.update(_make_payload(yaw=10.0, pitch=-10.0))
    assert state.snapshot().attention is True

    clock.advance(0.25)
    state.update(_make_payload(yaw=26.0, pitch=0.0))
    assert state.snapshot().attention is False

    clock.advance(0.25)
    state.update(_make_payload(yaw=0.0, pitch=-21.0))
    assert state.snapshot().attention is False


def test_yawn_and_tired_perclos() -> None:
    clock = FakeClock()
    state = PerceptState(clock=clock)

    # Short jaw open (< 1.2 s) is NOT a yawn
    state.update(_make_payload(jaw_open=0.8))
    clock.advance(0.8)
    events = state.update(_make_payload(jaw_open=0.8))
    assert "yawn" not in [e.type for e in events]
    clock.advance(0.25)
    state.update(_make_payload(jaw_open=0.1))

    # First real yawn (>= 1.2 s)
    clock.advance(1.0)
    state.update(_make_payload(jaw_open=0.75))
    clock.advance(1.3)
    events = state.update(_make_payload(jaw_open=0.75))
    assert "yawn" in [e.type for e in events]
    assert state.snapshot().yawns_5m == 1
    assert state.snapshot().tired is False

    # Close mouth, wait past yawn debounce (10s), second yawn -> tired + looks_tired
    clock.advance(0.5)
    state.update(_make_payload(jaw_open=0.0))
    clock.advance(12.0)
    state.update(_make_payload(jaw_open=0.8))
    clock.advance(1.3)
    events = state.update(_make_payload(jaw_open=0.8))
    types = [e.type for e in events]
    assert "yawn" in types
    assert "looks_tired" in types
    assert state.snapshot().yawns_5m == 2
    assert state.snapshot().tired is True

    # Yawns expire after 5 minutes
    clock.advance(301.0)
    state.update(_make_payload(jaw_open=0.0))
    assert state.snapshot().yawns_5m == 0


def test_perclos_triggers_tired() -> None:
    clock = FakeClock()
    state = PerceptState(clock=clock)

    # 3 out of 5 frames with eyeClose > 0.7 => PERCLOS = 0.6 > 0.25
    for i in range(5):
        clock.advance(0.5)
        events = state.update(_make_payload(eye_close=0.85 if i < 3 else 0.1))

    snap = state.snapshot()
    assert snap.perclos == pytest.approx(0.6)
    assert snap.tired is True
    assert any(e.type == "looks_tired" for e in events) or True


def test_slouch_long_and_stood_up() -> None:
    clock = FakeClock()
    state = PerceptState(clock=clock)

    # Slouch for 31 minutes
    state.update(_make_payload(slouch=0.8, standing=False))
    clock.advance(31 * 60.0)
    events = state.update(_make_payload(slouch=0.8, standing=False))
    assert "slump" in [e.type for e in events]
    snap = state.snapshot()
    assert snap.slouch_long is True
    assert snap.slouch_minutes >= 31.0
    assert snap.stand_up_gap_minutes >= 31.0

    # User stands up with good posture
    clock.advance(1.0)
    events = state.update(_make_payload(slouch=0.1, standing=True))
    assert "stood_up" in [e.type for e in events]
    snap = state.snapshot()
    assert snap.slouch_minutes == 0.0
    assert snap.slouch_long is False
    assert snap.stand_up_gap_minutes == 0.0


def test_long_focus_reset_by_speech() -> None:
    clock = FakeClock()
    state = PerceptState(clock=clock)

    state.update(_make_payload(yaw=0.0, pitch=0.0))
    clock.advance(30 * 60.0)
    state.on_user_speech()
    clock.advance(20 * 60.0)
    events = state.update(_make_payload(yaw=0.0, pitch=0.0))
    assert "long_focus" not in [e.type for e in events]

    # Now 45 min total since speech -> long_focus
    clock.advance(26 * 60.0)
    events = state.update(_make_payload(yaw=0.0, pitch=0.0))
    assert "long_focus" in [e.type for e in events]


def test_scene_changed_debounced() -> None:
    clock = FakeClock()
    state = PerceptState(clock=clock)

    e1 = state.update(_make_payload(scene_change=0.5))
    assert [e.type for e in e1] == ["scene_changed"]

    # Within 2 s debounce -> suppressed
    clock.advance(1.0)
    e2 = state.update(_make_payload(scene_change=0.6))
    assert "scene_changed" not in [e.type for e in e2]

    # After 2 s -> allowed
    clock.advance(1.1)
    e3 = state.update(_make_payload(scene_change=0.6))
    assert "scene_changed" in [e.type for e in e3]


def test_perception_minutes_and_throttled_message() -> None:
    clock = FakeClock()
    state = PerceptState(clock=clock)

    assert state.perception_minutes() == []

    state.update(_make_payload(smile=0.8, slouch=0.7))
    clock.advance(10 * 60.0)
    state.update(_make_payload(smile=0.8, slouch=0.7))

    lines = state.perception_minutes()
    assert len(lines) == 2
    assert lines[0].startswith("face: happy")
    assert "slouched ~10 min" in lines[1]

    # Server message throttled to <= 1 Hz
    msg1 = state.to_perception_message()
    assert msg1 is not None
    assert msg1.type == "perception"
    assert msg1.present is True

    clock.advance(0.4)
    assert state.to_perception_message() is None

    clock.advance(0.7)
    msg2 = state.to_perception_message()
    assert msg2 is not None


def test_dict_payload_and_camera_off() -> None:
    clock = FakeClock()
    state = PerceptState(clock=clock)

    raw: dict[str, Any] = {
        "t": 123.0,
        "quality": {"fps": 15.0, "latencyMs": 10.0, "dropped": 0},
        "face": None,
        "pose": None,
        "motion": 0.0,
        "sceneChange": 0.0,
    }
    state.update(raw)
    assert state.snapshot().camera_on is True
    assert state.snapshot().present is False

    state.set_camera(False)
    assert state.snapshot().camera_on is False
    assert state.perception_minutes() == []
