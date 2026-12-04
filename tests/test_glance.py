"""Tests for backend.core.glance (SceneNote, GlancePolicy, keyframe validation, E17, privacy)."""

from __future__ import annotations

import asyncio
import base64
import io
import logging
from pathlib import Path

import pytest
from PIL import Image

from backend.core.glance import (
    MAX_KEYFRAME_BYTES,
    GlancePolicy,
    GlanceStage,
    KeyframeValidationError,
    SceneExpressions,
    SceneNote,
    SceneNoteTracker,
    validate_keyframe,
)
from backend.core.percept import PerceptEvent


class FakeClock:
    def __init__(self, start: float = 500.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> float:
        self.t += seconds
        return self.t


def _make_jpeg(width: int = 320, height: int = 240, color: tuple[int, int, int] = (40, 80, 120)) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (width, height), color=color)
    img.save(buf, format="JPEG", quality=80)
    return buf.getvalue()


class FakeGlanceStage:
    def __init__(self, *, fail: bool = False, delay_s: float = 0.0) -> None:
        self.fail = fail
        self.delay_s = delay_s
        self.calls: int = 0
        self.last_previous: SceneNote | None = None

    async def glance(
        self, jpeg_bytes: bytes, previous: SceneNote | None = None
    ) -> SceneNote:
        self.calls += 1
        self.last_previous = previous
        if self.delay_s > 0:
            await asyncio.sleep(self.delay_s)
        if self.fail:
            raise RuntimeError("VLM inference failed")
        return SceneNote(
            scene="dim room at desk",
            activity="coding on laptop",
            objects=["laptop", "mug"],
            person_present=True,
            expressions=SceneExpressions(face="focused", gaze="screen", posture="upright"),
            changes="none" if previous is None else "picked up mug",
        )

    async def ask(self, jpeg_bytes: bytes, question: str) -> str:
        return f"answered: {question}"


def test_scene_note_format_for_now() -> None:
    note = SceneNote(
        scene="at desk, dim room",
        activity="coding",
        objects=["laptop", "mug"],
        person_present=True,
        expressions=SceneExpressions(face="neutral", gaze="screen", posture="upright"),
        changes="",
    )
    formatted = note.format_for_now(40.2)
    assert formatted == "sees(40s ago): at desk, dim room, coding, laptop, mug"


def test_validate_keyframe_caps() -> None:
    ok_jpeg = _make_jpeg(640, 480)
    assert validate_keyframe(ok_jpeg) == (640, 480)

    with pytest.raises(KeyframeValidationError, match="empty"):
        validate_keyframe(b"")

    with pytest.raises(KeyframeValidationError, match="not a valid JPEG"):
        validate_keyframe(b"PNG_NOT_JPEG_DATA")

    with pytest.raises(KeyframeValidationError, match="exceeds cap"):
        validate_keyframe(b"\xff\xd8" + b"\x00" * MAX_KEYFRAME_BYTES)

    too_wide = _make_jpeg(641, 480)
    with pytest.raises(KeyframeValidationError, match="exceed max 640px"):
        validate_keyframe(too_wide)

    too_tall = _make_jpeg(480, 800)
    with pytest.raises(KeyframeValidationError, match="exceed max 640px"):
        validate_keyframe(too_tall)


def test_glance_policy_rules() -> None:
    clock = FakeClock(100.0)
    policy = GlancePolicy(min_interval_s=2.0, idle_interval_s=120.0, speech_guard_s=1.0, clock=clock)

    # Camera off -> never
    assert policy.should_glance(camera_on=False) is None

    # Initial idle refresh when camera on
    assert policy.should_glance(camera_on=True) == "idle_refresh"
    policy.record_glance()

    # Within min interval (2s) -> blocked even with scene_changed
    clock.advance(1.5)
    ev_scene = [PerceptEvent(type="scene_changed", t=clock())]
    assert policy.should_glance(camera_on=True, events=ev_scene) is None

    # Past min interval -> scene_changed triggers
    clock.advance(0.6)
    assert policy.should_glance(camera_on=True, events=ev_scene) == "scene_changed"

    # Never during first second of user speech
    assert (
        policy.should_glance(
            camera_on=True,
            events=ev_scene,
            is_user_speaking=True,
            speech_started_at=clock() - 0.5,
        )
        is None
    )

    # After 1.0 s of speech -> allowed
    assert (
        policy.should_glance(
            camera_on=True,
            events=ev_scene,
            is_user_speaking=True,
            speech_started_at=clock() - 1.1,
        )
        == "scene_changed"
    )
    policy.record_glance()

    # No events -> wait for idle_interval_s (120 s)
    clock.advance(60.0)
    assert policy.should_glance(camera_on=True) is None
    clock.advance(60.5)
    assert policy.should_glance(camera_on=True) == "idle_refresh"


@pytest.mark.asyncio
async def test_scene_note_tracker_e17_keeps_last_note_and_age() -> None:
    clock = FakeClock(1000.0)
    tracker = SceneNoteTracker(clock=clock, deadline_s=0.05)
    stage: GlanceStage = FakeGlanceStage()
    jpeg = _make_jpeg()

    note1 = await tracker.run_glance(stage, jpeg)
    assert note1 is not None
    assert tracker.age_s() == 0.0

    clock.advance(15.0)
    assert tracker.age_s() == pytest.approx(15.0)

    # E17: failing stage keeps previous SceneNote and original age
    failing = FakeGlanceStage(fail=True)
    note2 = await tracker.run_glance(failing, jpeg)
    assert note2 == note1
    assert tracker.age_s() == pytest.approx(15.0)

    # E17: timeout keeps previous SceneNote
    slow = FakeGlanceStage(delay_s=0.2)
    note3 = await tracker.run_glance(slow, jpeg)
    assert note3 == note1
    assert tracker.age_s() == pytest.approx(15.0)


@pytest.mark.asyncio
async def test_privacy_keyframes_never_written_to_disk_or_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    caplog.set_level(logging.DEBUG)

    jpeg = _make_jpeg(160, 120, color=(12, 34, 56))
    b64_snippet = base64.b64encode(jpeg[:32]).decode("ascii")
    hex_snippet = jpeg[:16].hex()

    tracker = SceneNoteTracker()
    await tracker.run_glance(FakeGlanceStage(), jpeg)
    await tracker.run_glance(FakeGlanceStage(fail=True), jpeg)
    await tracker.run_glance(FakeGlanceStage(), b"not_a_jpeg_secret_bytes")

    # No files created in cwd
    assert list(tmp_path.iterdir()) == []

    # No raw/base64/hex keyframe bytes in logs
    log_text = caplog.text
    assert b64_snippet not in log_text
    assert hex_snippet not in log_text
    assert "not_a_jpeg_secret_bytes" not in log_text
