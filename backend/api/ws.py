"""WebSocket endpoint — the voice/text conversation channel.

Protocol (client -> server):
  binary frames            16 kHz int16 mono PCM mic audio
  {"type":"set_session","session_id": str|null, "persona": str|null}
  {"type":"user_text","text": str}
  {"type":"mute","muted": bool}
  {"type":"video_frame","data": str}   base64-encoded JPEG, ~200ms interval

Protocol (server -> client):
  binary frames            24 kHz int16 mono PCM TTS audio
  {"type":"session","session_id": str, "persona": str}
  {"type":"state","state":"listening"|"transcribing"|"generating"|"speaking"}
  {"type":"user_transcript","text": str, "language": str, "language_probability": float}
  {"type":"assistant_delta","text": str}
  {"type":"assistant_greeting","text": str}   # proactive opening (Lyra)
  {"type":"assistant_done","text": str}
  {"type":"interrupted"}
  {"type":"emotion","label": str, "confidence": float, "source": str}
  {"type":"error","message": str}
"""

import asyncio
import json
import logging
import time
from typing import Any, get_args

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from backend.api.protocol import (
    PROTOCOL_VERSION,
    BinaryTag,
    CloseCode,
    ErrorCode,
    ServerMessage,
    pack_binary_frame,
    turn_id_hash,
    unpack_binary_frame,
)
from backend.config import friend_settings, settings
from backend.core.companion import BrainReviewer, Companion, DbRelationshipStore
from backend.core.context_v4 import V4ContextAssembler
from backend.core.emotion import EmotionBuffer, EmotionFusion
from backend.core.pipeline import ConversationPipeline
from backend.core.vad import TurnDetector

logger = logging.getLogger(__name__)
router = APIRouter()

# type -> pydantic model for every protocol-v4 server message (the single source of truth is protocol.py)
_V4_MODELS = {
    m.model_fields["type"].default: m for m in get_args(get_args(ServerMessage)[0])
}
# v3 message names that map onto a v4 one
_V4_RENAME = {"assistant_greeting": "assistant_delta"}


def to_v4(msg: dict[str, Any]) -> dict[str, Any] | None:
    """Project a pipeline message onto the v4 schema: rename, drop unknown fields, drop non-v4 types."""
    kind = _V4_RENAME.get(msg.get("type", ""), msg.get("type", ""))
    model = _V4_MODELS.get(kind)
    if model is None:
        return None
    data = {k: v for k, v in msg.items() if k in model.model_fields and k != "type"}
    try:
        return model(type=kind, **data).model_dump(mode="json", exclude_none=True)
    except Exception:
        logger.debug("dropping message that does not fit protocol v4: %s", kind, exc_info=True)
        return None


class Wire:
    """Per-connection output: v3 = raw JSON + raw PCM; v4 = projected JSON + tagged binary frames."""

    def __init__(self, ws: WebSocket) -> None:
        self.ws = ws
        self.v4 = False
        self.seq = 0
        self.turn_id = lambda: ""

    async def send_json(self, msg: dict[str, Any]) -> None:
        if not self.v4:
            await self.ws.send_json(msg)
            return
        out = to_v4(msg)
        if out is not None:
            await self.ws.send_json(out)

    async def send_bytes(self, pcm: bytes) -> None:
        if not self.v4:
            await self.ws.send_bytes(pcm)
            return
        self.seq += 1
        await self.ws.send_bytes(
            pack_binary_frame(BinaryTag.TTS_PCM16, self.seq, pcm, turn_hash=turn_id_hash(self.turn_id()))
        )


class KeyframeBroker:
    """Hands the 0x03 JPEG the client sends after `request_keyframe` to whoever is waiting for it."""

    def __init__(self) -> None:
        self._waiter: asyncio.Future[bytes] | None = None

    async def wait(self, timeout: float) -> bytes | None:
        loop = asyncio.get_running_loop()
        self._waiter = loop.create_future()
        try:
            return await asyncio.wait_for(self._waiter, timeout)
        except asyncio.TimeoutError:
            return None
        finally:
            self._waiter = None

    def deliver(self, jpeg: bytes) -> None:
        if self._waiter is not None and not self._waiter.done():
            self._waiter.set_result(jpeg)


async def _fer_loop(
    fer,
    fer_buffer: EmotionBuffer,
    frame_queue: asyncio.Queue,
    interval_s: float,
) -> None:
    """Background task: consume video frames, run FER at configured interval."""
    loop = asyncio.get_running_loop()
    while True:
        try:
            b64_data = await asyncio.wait_for(frame_queue.get(), timeout=5.0)
        except asyncio.TimeoutError:
            continue
        except asyncio.CancelledError:
            break

        try:
            result = await loop.run_in_executor(None, fer.predict_from_base64, b64_data)
            if result is not None:
                fer_buffer.push(result)
        except Exception:
            logger.debug("FER inference failed on frame", exc_info=True)

        await asyncio.sleep(interval_s)


@router.websocket("/ws/chat")
async def chat_websocket(websocket: WebSocket):
    app = websocket.app
    await websocket.accept()
    wire = Wire(websocket)
    keyframes = KeyframeBroker()

    turn_detector = TurnDetector(
        vad=app.state.make_vad(),
        threshold=settings.VAD_THRESHOLD,
        min_speech_s=settings.VAD_MIN_SPEECH_S,
        end_silence_s=settings.VAD_END_SILENCE_S,
    )

    # Emotion components (may be None if disabled or load failed)
    fer_buffer = EmotionBuffer() if app.state.fer else None
    emotion_fusion = EmotionFusion(
        voice_weight=settings.EMOTION_VOICE_WEIGHT,
        face_weight=settings.EMOTION_FACE_WEIGHT,
        face_confidence_threshold=settings.EMOTION_FER_CONFIDENCE_THRESHOLD,
    ) if settings.EMOTION_ENABLED else None

    memory = getattr(app.state, "memory", None)
    companion = Companion(
        reviewer=BrainReviewer(app.state.brain) if getattr(app.state, "brain", None) is not None else None,
        relationship_store=DbRelationshipStore(app.state.store),
        ledger=None,
        initiative_level=friend_settings.INITIATIVE_LEVEL,
        cooldown_min=friend_settings.INITIATIVE_COOLDOWN_MIN,
    )
    pipeline_ref: list[ConversationPipeline] = []
    context_assembler = V4ContextAssembler(
        app.state.store,
        companion,
        memory=memory,
        llm_max_tokens=settings.LLM_MAX_TOKENS,
        lang_getter=lambda: (
            pipeline_ref[0]._last_lang if pipeline_ref else "en",
            pipeline_ref[0].lang_pin if pipeline_ref else "auto",
        ),
    )

    pipeline = ConversationPipeline(
        stt=app.state.stt,
        tts=app.state.tts,
        llm=app.state.llm,
        turn_detector=turn_detector,
        db=app.state.store,
        personas=app.state.personas,
        context_tokens=settings.LLM_CONTEXT_TOKENS,
        send_json=wire.send_json,
        send_bytes=wire.send_bytes,
        stats=app.state.stats,
        ser=app.state.ser,
        fer_buffer=fer_buffer,
        emotion_fusion=emotion_fusion,
        ser_min_audio_s=settings.EMOTION_SER_MIN_AUDIO_S,
        ser_confidence_threshold=settings.EMOTION_SER_CONFIDENCE_THRESHOLD,
        context_assembler=context_assembler,
        memory_extractor=app.state.memory_extractor,
        memory_consolidator=app.state.memory_consolidator,
    )
    pipeline_ref.append(pipeline)
    pipeline.companion = companion
    pipeline.memory = memory
    wire.turn_id = lambda: pipeline.turn_id
    pipeline.allow_barge_in = settings.ALLOW_BARGE_IN
    pipeline.echo_tail_s = settings.ECHO_TAIL_S

    async def on_look() -> str | None:
        """[look] route: wait for the client's keyframe, describe it with the LOCAL vision model (D-50)."""
        jpeg = await keyframes.wait(settings.KEYFRAME_TIMEOUT_S)
        if jpeg is None:
            return "You couldn't see anything just now (camera off or no picture): say so naturally."
        glance = getattr(app.state, "glance", None)
        if glance is None:
            return "You got a picture but have no way to look at it right now: say so naturally."
        question = pipeline.last_user_text or "What is happening in front of the camera?"
        answer = await glance.ask(jpeg, question)
        return f"What you can see right now (from the camera): {answer}"

    pipeline.on_look = on_look
    app.state.glance_keyframes = keyframes

    # FER background loop (started on first video frame)
    fer_task: asyncio.Task | None = None
    frame_queue: asyncio.Queue[str] = asyncio.Queue(maxsize=2)

    async def initiative_loop() -> None:
        """Every 30 s ask the companion whether to speak up; open loops come from the archive."""
        from backend.core.initiative import OpenLoopItem

        while True:
            await asyncio.sleep(30.0)
            if not wire.v4 or pipeline.session_id is None:
                continue
            try:
                loops: list[OpenLoopItem] = []
                if memory is not None:
                    rows = await memory.knowledge.fetch_all("SELECT * FROM open_loops WHERE status IN ('open','followed_up')")
                    for r in rows:
                        try:
                            loops.append(OpenLoopItem.model_validate({
                                "id": r["id"], "text": r["text"], "kind": r["kind"], "due_at": r.get("due_at"),
                                "status": r["status"], "followups": r.get("followups", 0) or 0,
                            }))
                        except Exception:
                            continue
                state = "listening" if not pipeline._busy else "busy"
                instruction, to_drop = await companion.initiative_tick(pipeline_state=state, open_loops=loops)
                if memory is not None:
                    for lid in to_drop:
                        await memory.knowledge.set_loop_status(lid, "dropped")
                if instruction:
                    pipeline.start_initiative(instruction)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.debug("initiative tick failed", exc_info=True)

    initiative_task = asyncio.create_task(initiative_loop())

    try:
        while True:
            data = await websocket.receive()
            if data.get("type") == "websocket.disconnect":
                break

            if "bytes" in data and data["bytes"] is not None:
                if wire.v4:
                    try:
                        frame = unpack_binary_frame(data["bytes"])
                    except ValueError:
                        continue
                    if frame.tag == BinaryTag.MIC_PCM16:
                        await pipeline.handle_audio(frame.payload)
                    elif frame.tag == BinaryTag.KEYFRAME_JPEG:
                        keyframes.deliver(frame.payload)
                else:
                    await pipeline.handle_audio(data["bytes"])
            elif "text" in data and data["text"] is not None:
                try:
                    msg = json.loads(data["text"])
                except json.JSONDecodeError:
                    continue

                match msg.get("type"):
                    case "hello":
                        if msg.get("protocol") != PROTOCOL_VERSION:
                            wire.v4 = True
                            await wire.send_json({
                                "type": "error", "code": ErrorCode.PROTOCOL_MISMATCH.value,
                                "message": "App updated, reload.", "retryable": False,
                            })
                            await websocket.close(code=CloseCode.PROTOCOL_MISMATCH)
                            break
                        wire.v4 = True
                        previous = getattr(app.state, "active_ws", None)
                        if previous is not None and previous is not websocket:
                            try:
                                await previous.close(code=CloseCode.TAKEN_OVER)
                            except Exception:
                                pass
                        app.state.active_ws = websocket
                        pipeline.lang_pin = msg.get("lang_pin", "auto")
                        session_id = await pipeline.set_session(msg.get("session_id"), None)
                        await wire.send_json({"type": "session", "session_id": session_id, "profile_version": 0})
                        await wire.send_json({"type": "state", "state": "listening"})
                    case "ping":
                        await wire.send_json({"type": "pong", "t": msg.get("t", 0)})
                    case "set_lang":
                        pipeline.lang_pin = msg.get("pin", "auto")
                    case "quiet":
                        pipeline.quiet_until = time.monotonic() + 60.0 * float(msg.get("minutes", 0) or 0)
                        companion.quiet_until = pipeline.quiet_until
                    case "camera":
                        companion.set_camera(bool(msg.get("on")))
                    case "percept":
                        for event in companion.percept.update({k: v for k, v in msg.items() if k != "type"}):
                            if memory is not None and pipeline.session_id:
                                from backend.memory.archive import ObservationWrite
                                memory.events.enqueue(ObservationWrite(
                                    session_id=pipeline.session_id, kind="event", text=str(event.type),
                                ))
                        note = companion.percept.to_perception_message()
                        if note is not None:
                            await wire.send_json(note.model_dump(mode="json"))
                    case "playback":
                        pass  # echo-guard timing is server-side today
                    case "set_session":
                        session_id = await pipeline.set_session(
                            msg.get("session_id"), msg.get("persona")
                        )
                        await websocket.send_json({
                            "type": "session",
                            "session_id": session_id,
                            "persona": pipeline.persona.id,
                        })
                        await websocket.send_json({"type": "state", "state": "listening"})
                    case "user_text":
                        if pipeline.session_id is None:
                            await pipeline.set_session(None)
                            await websocket.send_json({
                                "type": "session",
                                "session_id": pipeline.session_id,
                                "persona": pipeline.persona.id,
                            })
                        await pipeline.handle_text(msg.get("text", ""))
                    case "mute":
                        pipeline.muted = bool(msg.get("muted"))
                    case "video_frame":
                        b64 = msg.get("data")
                        if b64 and app.state.fer and fer_buffer is not None:
                            # Start FER loop on first frame
                            if fer_task is None:
                                fer_task = asyncio.create_task(
                                    _fer_loop(
                                        app.state.fer,
                                        fer_buffer,
                                        frame_queue,
                                        settings.EMOTION_FER_INTERVAL_MS / 1000,
                                    )
                                )
                            # Non-blocking put — drop frame if queue full (backpressure)
                            try:
                                frame_queue.put_nowait(b64)
                            except asyncio.QueueFull:
                                pass

    except WebSocketDisconnect:
        pass
    finally:
        if getattr(app.state, "active_ws", None) is websocket:
            app.state.active_ws = None
        initiative_task.cancel()
        if fer_task:
            fer_task.cancel()
            try:
                await fer_task
            except asyncio.CancelledError:
                pass
        await pipeline.shutdown()
