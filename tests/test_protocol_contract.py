"""Contract & round-trip tests for Protocol v4 (backend/api/protocol.py & gen_zod.py)."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from backend.api.protocol import (
    CLIENT_MESSAGE_ADAPTER,
    PROTOCOL_VERSION,
    SERVER_MESSAGE_ADAPTER,
    AssistantDeltaMessage,
    AssistantDoneMessage,
    BinaryTag,
    CameraMessage,
    CloseCode,
    ErrorCode,
    ErrorMessage,
    FaceBlendshapes,
    HelloMessage,
    InitiativeMessage,
    InterruptedMessage,
    MemoryEventMessage,
    MuteMessage,
    PerceptFace,
    PerceptMessage,
    PerceptPose,
    PerceptQuality,
    PerceptionMessage,
    PingMessage,
    PlaybackMessage,
    PongMessage,
    QuietMessage,
    RequestKeyframeMessage,
    RouteMessage,
    SceneMessage,
    SessionMessage,
    SetLangMessage,
    StateMessage,
    TraceMessage,
    UserTextMessage,
    UserTranscriptMessage,
    VoiceDegradedMessage,
    pack_binary_frame,
    turn_id_hash,
    unpack_binary_frame,
)
from scripts.gen_zod import SCHEMA_PATH, TS_PATH, build_combined_schema, generate_ts


def test_protocol_constants():
    assert PROTOCOL_VERSION == 4
    assert BinaryTag.MIC_PCM16 == 0x01
    assert BinaryTag.TTS_PCM16 == 0x02
    assert BinaryTag.KEYFRAME_JPEG == 0x03
    assert CloseCode.PROTOCOL_MISMATCH == 4400
    assert CloseCode.TAKEN_OVER == 4409
    assert CloseCode.INTERNAL == 1011
    assert {e.value for e in ErrorCode} == {
        "protocol_mismatch",
        "session_taken_over",
        "llm_unavailable",
        "llm_timeout",
        "tts_degraded",
        "hear_failed",
        "camera_unavailable",
        "keyframe_timeout",
        "memory_unavailable",
        "internal",
    }


def test_generated_protocol_files_not_stale():
    if not (REPO_ROOT_FRONTEND := SCHEMA_PATH.parents[2]).exists():
        pytest.skip("frontend/ not mounted in this test container")

    combined = build_combined_schema()
    expected_schema = json.dumps(combined, indent=2, sort_keys=True) + "\n"
    expected_ts = generate_ts(combined)

    assert SCHEMA_PATH.exists(), f"Missing {SCHEMA_PATH}; run scripts/gen_zod.py"
    assert TS_PATH.exists(), f"Missing {TS_PATH}; run scripts/gen_zod.py"
    assert SCHEMA_PATH.read_text(encoding="utf-8") == expected_schema, (
        "protocol.schema.json is stale; run scripts/gen_zod.py"
    )
    assert TS_PATH.read_text(encoding="utf-8") == expected_ts, (
        "protocol.gen.ts is stale; run scripts/gen_zod.py"
    )


@pytest.mark.parametrize(
    "msg",
    [
        HelloMessage(protocol=4, session_id="s-1", camera=True, lang_pin="ta"),
        HelloMessage(),
        UserTextMessage(text="vanakkam"),
        MuteMessage(muted=True),
        CameraMessage(on=False),
        PerceptMessage(
            t=1234.5,
            quality=PerceptQuality(fps=15.0, latencyMs=12.4, dropped=1),
            face=PerceptFace(
                yaw=2.5,
                pitch=-1.0,
                roll=0.5,
                bs=FaceBlendshapes(
                    smile=0.8,
                    frown=0.0,
                    browUp=0.1,
                    browDown=0.0,
                    eyeClose=0.05,
                    jawOpen=0.2,
                    squint=0.1,
                    cheekPuff=0.0,
                ),
            ),
            pose=PerceptPose(slouch=0.15, lean=0.02, standing=False),
            motion=0.12,
            sceneChange=0.03,
        ),
        PerceptMessage(
            t=2000.0,
            quality=PerceptQuality(fps=0.0, latencyMs=0.0, dropped=0),
            face=None,
            pose=None,
            motion=0.0,
            sceneChange=0.0,
        ),
        SetLangMessage(pin="en"),
        QuietMessage(minutes=15),
        PlaybackMessage(turn_id="t-1", chunk_seq=3, started_at=100.0, ended_at=100.4),
        PlaybackMessage(turn_id="t-2", chunk_seq=0, started_at=200.0),
        PingMessage(t=999.0),
    ],
)
def test_client_message_round_trip(msg):
    raw = msg.model_dump_json()
    parsed = CLIENT_MESSAGE_ADAPTER.validate_json(raw)
    assert parsed == msg


@pytest.mark.parametrize(
    "msg",
    [
        SessionMessage(session_id="s-1", profile_version=2),
        StateMessage(state="listening"),
        StateMessage(state="transcribing"),
        StateMessage(state="generating"),
        StateMessage(state="speaking"),
        UserTranscriptMessage(turn_id="t-1", text="hi", lang="en", ratio=0.0),
        AssistantDeltaMessage(turn_id="t-1", text="hey "),
        AssistantDoneMessage(turn_id="t-1", text="hey there", route="reflex"),
        RouteMessage(turn_id="t-1", mode="think"),
        InterruptedMessage(turn_id="t-1"),
        RequestKeyframeMessage(turn_id="t-1", reason="look"),
        RequestKeyframeMessage(reason="periodic"),
        SceneMessage(note="at desk with mug"),
        PerceptionMessage(present=True, attention=True, tired=False, face_affect="happy", cues=["smile"]),
        MemoryEventMessage(op="recalled", item={"id": "m-1", "text": "exam friday"}),
        InitiativeMessage(reason="silence_tier_1"),
        VoiceDegradedMessage(reason="tts_breaker_open"),
        TraceMessage(turn_id="t-1", stages={"stt_ms": 120, "ttft_ms": 420}),
        ErrorMessage(code=ErrorCode.LLM_TIMEOUT, message="timed out", retryable=True),
        PongMessage(t=999.0),
    ],
)
def test_server_message_round_trip(msg):
    raw = msg.model_dump_json()
    parsed = SERVER_MESSAGE_ADAPTER.validate_json(raw)
    assert parsed == msg


def test_invalid_messages_rejected():
    with pytest.raises(ValidationError):
        CLIENT_MESSAGE_ADAPTER.validate_json('{"type":"hello","protocol":3}')
    with pytest.raises(ValidationError):
        CLIENT_MESSAGE_ADAPTER.validate_json('{"type":"unknown","x":1}')
    with pytest.raises(ValidationError):
        CLIENT_MESSAGE_ADAPTER.validate_json('{"type":"quiet","minutes":-1}')
    with pytest.raises(ValidationError):
        SERVER_MESSAGE_ADAPTER.validate_json('{"type":"error","code":"nope","message":"x","retryable":false}')


def test_binary_frame_pack_unpack():
    mic_payload = b"\x01\x02\x03\x04" * 80
    mic_frame = pack_binary_frame(BinaryTag.MIC_PCM16, 42, mic_payload)
    assert len(mic_frame) == 9 + len(mic_payload)
    unpacked_mic = unpack_binary_frame(mic_frame)
    assert unpacked_mic.tag == BinaryTag.MIC_PCM16
    assert unpacked_mic.seq == 42
    assert unpacked_mic.turn_hash is None
    assert unpacked_mic.payload == mic_payload

    th = turn_id_hash("turn-abc-123")
    tts_payload = b"\x10\x20" * 120
    tts_frame = pack_binary_frame(BinaryTag.TTS_PCM16, 1001, tts_payload, turn_hash=th)
    assert len(tts_frame) == 13 + len(tts_payload)
    unpacked_tts = unpack_binary_frame(tts_frame)
    assert unpacked_tts.tag == BinaryTag.TTS_PCM16
    assert unpacked_tts.seq == 1001
    assert unpacked_tts.turn_hash == th
    assert unpacked_tts.payload == tts_payload

    jpg_payload = b"\xff\xd8\xff\xe0jpegdata"
    jpg_frame = pack_binary_frame(BinaryTag.KEYFRAME_JPEG, 7, jpg_payload)
    unpacked_jpg = unpack_binary_frame(jpg_frame)
    assert unpacked_jpg.tag == BinaryTag.KEYFRAME_JPEG
    assert unpacked_jpg.seq == 7
    assert unpacked_jpg.turn_hash is None
    assert unpacked_jpg.payload == jpg_payload


def test_binary_frame_validation_errors():
    with pytest.raises(ValueError):
        pack_binary_frame(BinaryTag.TTS_PCM16, 1, b"abc")
    with pytest.raises(ValueError):
        pack_binary_frame(BinaryTag.MIC_PCM16, 1, b"abc", turn_hash=123)
    with pytest.raises(ValueError):
        pack_binary_frame(0x99, 1, b"abc")
    with pytest.raises(ValueError):
        pack_binary_frame(BinaryTag.MIC_PCM16, -1, b"abc")
    with pytest.raises(ValueError):
        unpack_binary_frame(b"\x01\x00\x00")
    with pytest.raises(ValueError):
        unpack_binary_frame(b"\x02" + b"\x00" * 8)
    with pytest.raises(ValueError):
        unpack_binary_frame(b"\x7f" + b"\x00" * 8)
