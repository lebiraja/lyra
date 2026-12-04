"""ArchiveWriter: the write API for the total-recall archive (user-model 3-4).

Every method is a plain write. No LLM, no embedding: this runs on the hot path through
`EventWriter`. One `apply()` call is one transaction, and every write is idempotent so an
`EventWriter` retry after a partial failure cannot duplicate rows.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

from backend.db import Database, insert_event, insert_message
from backend.memory.audio import AudioArchive


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class MessageWrite(BaseModel):
    session_id: str
    role: Literal["user", "assistant"]
    content: str
    turn_id: str
    lang: str | None = None
    lang_ratio: float | None = None
    input_mode: Literal["voice", "text", "initiative", "greeting"] | None = None
    started_at: str | None = None
    ended_at: str | None = None
    spoken_text: str | None = None  # assistant: what was voiced before an interrupt
    interrupted: bool = False
    route: Literal["reflex", "think", "look"] | None = None
    importance: int | None = Field(default=None, ge=1, le=10)
    created_at: str | None = None


class SignalsWrite(BaseModel):
    turn_id: str
    voice_emotion: dict[str, float] | None = None
    valence: float | None = None
    arousal: float | None = None
    speech_rate_wpm: float | None = None
    pause_ratio: float | None = None
    face_affect: dict[str, float] | None = None
    attention: float | None = None
    present: float | None = None
    scene_note_id: int | None = None


class ObservationWrite(BaseModel):
    session_id: str | None = None
    at: str | None = None
    kind: Literal["scene", "event"]
    text: str  # text only: no pixels ever (S8)
    data: dict[str, Any] | None = None


class EventWrite(BaseModel):
    session_id: str
    event_type: str
    role: Literal["user", "assistant"] | None = None
    content: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class AudioWrite(BaseModel):
    turn_id: str
    opus: bytes
    duration_s: float | None = None


WriteItem = MessageWrite | SignalsWrite | ObservationWrite | EventWrite | AudioWrite


class ArchiveWriter:
    def __init__(self, db: Database, audio: AudioArchive | None = None) -> None:
        self.db = db
        self.audio = audio

    async def apply(self, items: Sequence[WriteItem]) -> None:
        clips = {}
        for item in items:
            if isinstance(item, AudioWrite) and self.audio is not None:
                clip = await self.audio.store(item.turn_id, item.opus, duration_s=item.duration_s)
                if clip is not None:
                    clips[item.turn_id] = clip
        async with self.db.transaction() as con:
            for item in items:
                if isinstance(item, MessageWrite):
                    await insert_message(
                        con, item.session_id, item.role, item.content,
                        item.model_dump(exclude={"session_id", "role", "content"}),
                    )
                    if item.role == "user":
                        await con.execute(
                            "UPDATE sessions SET title = ? WHERE id = ? AND title = 'New conversation'",
                            (item.content[:60], item.session_id),
                        )
                elif isinstance(item, SignalsWrite):
                    await con.execute(
                        """INSERT OR REPLACE INTO turn_signals
                           (turn_id, voice_emotion_json, valence, arousal, speech_rate_wpm, pause_ratio,
                            face_affect_json, attention, present, scene_note_id, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            item.turn_id,
                            json.dumps(item.voice_emotion) if item.voice_emotion is not None else None,
                            item.valence, item.arousal, item.speech_rate_wpm, item.pause_ratio,
                            json.dumps(item.face_affect) if item.face_affect is not None else None,
                            item.attention, item.present, item.scene_note_id, _now(),
                        ),
                    )
                elif isinstance(item, ObservationWrite):
                    await con.execute(
                        "INSERT INTO observations (session_id, at, kind, text, json) VALUES (?, ?, ?, ?, ?)",
                        (
                            item.session_id, item.at or _now(), item.kind, item.text,
                            json.dumps(item.data, ensure_ascii=False) if item.data else None,
                        ),
                    )
                elif isinstance(item, EventWrite):
                    await insert_event(
                        con, item.session_id, item.event_type, item.role, item.content, item.metadata
                    )
                elif item.turn_id in clips:
                    clip = clips[item.turn_id]
                    await con.execute(
                        """INSERT OR REPLACE INTO audio_clips (turn_id, path, duration_s, sha256, created_at)
                           VALUES (?, ?, ?, ?, ?)""",
                        (clip.turn_id, clip.path, clip.duration_s, clip.sha256, _now()),
                    )
