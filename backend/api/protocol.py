"""Protocol v4 single source of truth (Pydantic v2 + binary frame helpers).

Pure Python (stdlib + pydantic only) — no imports from the rest of the backend.
"""

from __future__ import annotations

import struct
from enum import Enum, IntEnum
from typing import Annotated, Any, Literal, NamedTuple, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

PROTOCOL_VERSION: int = 4


class BinaryTag(IntEnum):
    """Binary WebSocket frame tag (byte 0)."""

    MIC_PCM16 = 0x01       # client -> server: 16 kHz mono int16 PCM
    TTS_PCM16 = 0x02       # server -> client: 24 kHz mono int16 PCM
    KEYFRAME_JPEG = 0x03   # client -> server: JPEG <= 640px long edge


class CloseCode(IntEnum):
    """WebSocket close codes (plan §13)."""

    PROTOCOL_MISMATCH = 4400
    TAKEN_OVER = 4409
    INTERNAL = 1011


class ErrorCode(str, Enum):
    """Structured WebSocket error codes (plan §13)."""

    PROTOCOL_MISMATCH = "protocol_mismatch"
    SESSION_TAKEN_OVER = "session_taken_over"
    LLM_UNAVAILABLE = "llm_unavailable"
    LLM_TIMEOUT = "llm_timeout"
    TTS_DEGRADED = "tts_degraded"
    HEAR_FAILED = "hear_failed"
    CAMERA_UNAVAILABLE = "camera_unavailable"
    KEYFRAME_TIMEOUT = "keyframe_timeout"
    MEMORY_UNAVAILABLE = "memory_unavailable"
    INTERNAL = "internal"


LangPin = Literal["auto", "en", "ta"]
ConversationState = Literal["listening", "transcribing", "generating", "speaking"]
RouteMode = Literal["reflex", "think", "look"]


# ---- Perception payload (plan §10.1) ----


class PerceptQuality(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fps: float
    latencyMs: float
    dropped: int


class FaceBlendshapes(BaseModel):
    model_config = ConfigDict(extra="forbid")

    smile: float
    frown: float
    browUp: float
    browDown: float
    eyeClose: float
    jawOpen: float
    squint: float
    cheekPuff: float


class PerceptFace(BaseModel):
    model_config = ConfigDict(extra="forbid")

    yaw: float
    pitch: float
    roll: float
    bs: FaceBlendshapes


class PerceptPose(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slouch: float
    lean: float
    standing: bool


class PerceptPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    t: float
    quality: PerceptQuality
    face: PerceptFace | None = None
    pose: PerceptPose | None = None
    motion: float
    sceneChange: float


# ---- Client -> Server JSON messages (plan §13) ----


class HelloMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["hello"] = "hello"
    protocol: Literal[4] = 4
    session_id: str | None = None
    camera: bool = False
    lang_pin: LangPin = "auto"


class UserTextMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["user_text"] = "user_text"
    text: str


class MuteMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["mute"] = "mute"
    muted: bool


class CameraMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["camera"] = "camera"
    on: bool


class PerceptMessage(PerceptPayload):
    model_config = ConfigDict(extra="forbid")

    type: Literal["percept"] = "percept"


class SetLangMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["set_lang"] = "set_lang"
    pin: LangPin


class QuietMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["quiet"] = "quiet"
    minutes: int = Field(ge=0)


class PlaybackMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["playback"] = "playback"
    turn_id: str
    chunk_seq: int = Field(ge=0)
    started_at: float
    ended_at: float | None = None


class PingMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["ping"] = "ping"
    t: float


ClientMessage = Annotated[
    Union[
        HelloMessage,
        UserTextMessage,
        MuteMessage,
        CameraMessage,
        PerceptMessage,
        SetLangMessage,
        QuietMessage,
        PlaybackMessage,
        PingMessage,
    ],
    Field(discriminator="type"),
]

CLIENT_MESSAGE_ADAPTER: TypeAdapter[ClientMessage] = TypeAdapter(ClientMessage)


# ---- Server -> Client JSON messages (plan §13) ----


class SessionMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["session"] = "session"
    session_id: str
    profile_version: int


class StateMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["state"] = "state"
    state: ConversationState


class UserTranscriptMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["user_transcript"] = "user_transcript"
    turn_id: str
    text: str
    lang: str
    ratio: float


class AssistantDeltaMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["assistant_delta"] = "assistant_delta"
    turn_id: str
    text: str


class AssistantDoneMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["assistant_done"] = "assistant_done"
    turn_id: str
    text: str
    route: RouteMode


class RouteMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["route"] = "route"
    turn_id: str
    mode: RouteMode


class InterruptedMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["interrupted"] = "interrupted"
    turn_id: str


class RequestKeyframeMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["request_keyframe"] = "request_keyframe"
    turn_id: str | None = None
    reason: str


class SceneMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["scene"] = "scene"
    note: str


class PerceptionMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["perception"] = "perception"
    present: bool
    attention: bool
    tired: bool
    face_affect: str | None = None
    cues: list[str] | None = None


class MemoryEventMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["memory_event"] = "memory_event"
    op: str
    item: dict[str, Any]


class InitiativeMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["initiative"] = "initiative"
    reason: str


class VoiceDegradedMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["voice_degraded"] = "voice_degraded"
    reason: str


class TraceMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["trace"] = "trace"
    turn_id: str
    stages: dict[str, Any]


class ErrorMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["error"] = "error"
    code: ErrorCode
    message: str
    retryable: bool


class PongMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["pong"] = "pong"
    t: float


ServerMessage = Annotated[
    Union[
        SessionMessage,
        StateMessage,
        UserTranscriptMessage,
        AssistantDeltaMessage,
        AssistantDoneMessage,
        RouteMessage,
        InterruptedMessage,
        RequestKeyframeMessage,
        SceneMessage,
        PerceptionMessage,
        MemoryEventMessage,
        InitiativeMessage,
        VoiceDegradedMessage,
        TraceMessage,
        ErrorMessage,
        PongMessage,
    ],
    Field(discriminator="type"),
]

SERVER_MESSAGE_ADAPTER: TypeAdapter[ServerMessage] = TypeAdapter(ServerMessage)


# ---- Binary frame pack/unpack helpers ----

_HEADER_BASE = struct.Struct("!BQ")     # byte 0: tag (u8), bytes 1-8: seq (u64)
_HEADER_TTS = struct.Struct("!BQI")     # + bytes 9-12: turn_id hash (u32)


class BinaryFrame(NamedTuple):
    tag: BinaryTag
    seq: int
    payload: bytes
    turn_hash: int | None = None


def turn_id_hash(turn_id: str) -> int:
    """Deterministic FNV-1a 32-bit hash of turn_id for 0x02 binary headers."""
    h = 0x811C9DC5
    for b in turn_id.encode("utf-8"):
        h ^= b
        h = (h * 0x01000193) & 0xFFFFFFFF
    return h


def pack_binary_frame(
    tag: BinaryTag | int,
    seq: int,
    payload: bytes,
    *,
    turn_hash: int | None = None,
) -> bytes:
    """Pack a tagged binary WebSocket frame."""
    btag = BinaryTag(tag)
    if seq < 0 or seq >= (1 << 64):
        raise ValueError(f"seq out of uint64 range: {seq}")
    if btag == BinaryTag.TTS_PCM16:
        if turn_hash is None:
            raise ValueError("turn_hash is required for TTS_PCM16 (0x02) frames")
        if turn_hash < 0 or turn_hash >= (1 << 32):
            raise ValueError(f"turn_hash out of uint32 range: {turn_hash}")
        return _HEADER_TTS.pack(int(btag), seq, turn_hash) + payload
    if turn_hash is not None:
        raise ValueError(f"turn_hash is only valid for TTS_PCM16 (0x02) frames, got {btag!r}")
    return _HEADER_BASE.pack(int(btag), seq) + payload


def unpack_binary_frame(data: bytes) -> BinaryFrame:
    """Unpack a tagged binary WebSocket frame."""
    if len(data) < _HEADER_BASE.size:
        raise ValueError(f"binary frame too short: {len(data)} bytes")
    btag = BinaryTag(data[0])
    if btag == BinaryTag.TTS_PCM16:
        if len(data) < _HEADER_TTS.size:
            raise ValueError(f"TTS_PCM16 frame too short: {len(data)} bytes")
        _, seq, thash = _HEADER_TTS.unpack_from(data, 0)
        return BinaryFrame(tag=btag, seq=seq, payload=data[_HEADER_TTS.size :], turn_hash=thash)
    _, seq = _HEADER_BASE.unpack_from(data, 0)
    return BinaryFrame(tag=btag, seq=seq, payload=data[_HEADER_BASE.size :], turn_hash=None)
