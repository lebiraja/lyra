"""FastAPI app for the Indic-Mio TTS microservice (port 8081).

Importable without torch installed. Serializes concurrent synthesis requests.
"""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from tts_service.engine import (
    FakeEngine,
    IndicMioEngine,
    TTSEngine,
    VRAMMode,
    map_mood_to_emotion,
)


class SynthesizeRequest(BaseModel):
    text: str
    language: Literal["Tamil", "English"] = "English"
    emotion: str | None = None
    voice: str = "lyra"
    turn_id: str = ""
    chunk_id: int = 0


class HealthResponse(BaseModel):
    status: str
    mode: VRAMMode
    vram_mb: int
    voice_loaded: bool
    warm: bool


def create_app(engine: TTSEngine | None = None) -> FastAPI:
    """Create the TTS FastAPI application with an injectable TTSEngine."""
    synth_lock = asyncio.Lock()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        eng = getattr(app.state, "engine", None)
        if eng is None:
            if os.environ.get("TTS_ENGINE", "").lower() == "fake":
                eng = FakeEngine()
            else:
                try:
                    eng = IndicMioEngine()
                except Exception:
                    eng = FakeEngine(mode="unavailable", vram_mb=0)
            app.state.engine = eng
        eng.warmup()
        yield

    app = FastAPI(title="Lyra TTS Service", version="4.0.0", lifespan=lifespan)
    if engine is not None:
        app.state.engine = engine

    def _get_engine() -> TTSEngine:
        eng = getattr(app.state, "engine", None)
        if eng is None:
            raise HTTPException(status_code=503, detail="TTS engine not initialized")
        return eng

    @app.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        eng = _get_engine()
        return HealthResponse(
            status="ok" if eng.mode != "unavailable" else "degraded",
            mode=eng.mode,
            vram_mb=eng.vram_mb,
            voice_loaded=eng.voice_loaded,
            warm=eng.warm,
        )

    @app.get("/voices")
    async def voices() -> list[str]:
        return _get_engine().voices()

    @app.post("/synthesize")
    async def synthesize(req: SynthesizeRequest) -> StreamingResponse:
        eng = _get_engine()
        if eng.mode == "unavailable":
            raise HTTPException(status_code=503, detail="TTS engine unavailable")

        emotion = map_mood_to_emotion(req.emotion, req.language)
        loop = asyncio.get_running_loop()

        await synth_lock.acquire()
        t0 = time.perf_counter()
        it = iter(eng.synthesize_stream(req.text, req.language, emotion, req.voice))
        try:
            first_chunk = await loop.run_in_executor(None, lambda: next(it, None))
        except Exception as exc:
            synth_lock.release()
            raise HTTPException(status_code=500, detail=str(exc)) from exc

        ttfa_ms = (time.perf_counter() - t0) * 1000.0

        async def _stream() -> AsyncIterator[bytes]:
            try:
                if first_chunk:
                    yield first_chunk
                while True:
                    chunk = await loop.run_in_executor(None, lambda: next(it, None))
                    if chunk is None:
                        break
                    if chunk:
                        yield chunk
            finally:
                synth_lock.release()

        return StreamingResponse(
            _stream(),
            media_type="application/octet-stream",
            headers={"X-TTFA-ms": f"{ttfa_ms:.1f}"},
        )

    return app


app = create_app()
