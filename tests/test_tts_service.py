"""Tests for tts_service (FastAPI app, FakeEngine, VRAM mode, mood mapping, serialization)."""

import asyncio
import sys
import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient

tts_service = pytest.importorskip("tts_service")

from tts_service.app import create_app  # noqa: E402
from tts_service.engine import (  # noqa: E402
    GB_BYTES,
    FakeEngine,
    TTSEngine,
    map_mood_to_emotion,
    select_vram_mode,
)


def test_importable_without_torch():
    import subprocess

    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; sys.modules['torch'] = None; import tts_service.app, tts_service.engine; assert 'torch' not in sys.modules or sys.modules['torch'] is None",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert isinstance(FakeEngine(), TTSEngine)


def test_vram_mode_selection():
    mode_bf16, mb1 = select_vram_mode(lambda: (int(1.6 * GB_BYTES), 6 * GB_BYTES))
    assert mode_bf16 == "gpu_bf16"
    assert mb1 >= 1638

    mode_int8, mb2 = select_vram_mode(lambda: (int(1.2 * GB_BYTES), 6 * GB_BYTES))
    assert mode_int8 == "gpu_int8"
    assert mb2 >= 1228

    mode_unavail, _ = select_vram_mode(lambda: (int(0.8 * GB_BYTES), 6 * GB_BYTES))
    assert mode_unavail == "unavailable"


def test_mood_to_emotion_mapping():
    assert map_mood_to_emotion("happy", "English") == "happy"
    assert map_mood_to_emotion("anxious", "English") == "confused"
    assert map_mood_to_emotion("calm", "English") == "whisper"
    assert map_mood_to_emotion("frustrated", "Tamil") == "angry"
    assert map_mood_to_emotion("surprised", "Tamil") == "surprise"
    assert map_mood_to_emotion("unknown_mood", "English") is None
    assert map_mood_to_emotion(None, "Tamil") is None


def test_health_voices_and_synthesize():
    engine = FakeEngine(mode="gpu_bf16", vram_mb=2048)
    app = create_app(engine)

    with TestClient(app) as client:
        h = client.get("/health")
        assert h.status_code == 200
        body = h.json()
        assert body["status"] == "ok"
        assert body["mode"] == "gpu_bf16"
        assert body["voice_loaded"] is True
        assert body["warm"] is True

        v = client.get("/voices")
        assert v.status_code == 200
        assert v.json() == ["lyra"]

        r = client.post(
            "/synthesize",
            json={
                "text": "Hello there!",
                "language": "English",
                "emotion": "calm",
                "voice": "lyra",
                "turn_id": "t1",
                "chunk_id": 0,
            },
        )
        assert r.status_code == 200
        assert "X-TTFA-ms" in r.headers
        assert float(r.headers["X-TTFA-ms"]) >= 0.0
        assert len(r.content) == 9600
        assert len(r.content) % 2 == 0
        assert engine.calls[-1]["emotion"] == "whisper"


def test_unavailable_engine_returns_503():
    engine = FakeEngine(mode="unavailable", vram_mb=512)
    app = create_app(engine)
    with TestClient(app) as client:
        h = client.get("/health")
        assert h.status_code == 200
        assert h.json()["mode"] == "unavailable"
        assert h.json()["status"] == "degraded"

        r = client.post("/synthesize", json={"text": "Hello", "language": "English"})
        assert r.status_code == 503


async def test_concurrent_requests_are_serialized():
    active = 0
    max_active = 0
    lock = threading.Lock()

    class TrackingEngine(FakeEngine):
        def synthesize_stream(self, text, language="English", emotion=None, voice="lyra"):
            nonlocal active, max_active
            with lock:
                active += 1
                max_active = max(max_active, active)
            try:
                time.sleep(0.03)
                yield b"\x01\x02" * 100
                time.sleep(0.03)
                yield b"\x03\x04" * 100
            finally:
                with lock:
                    active -= 1

    app = create_app(TrackingEngine())
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r1, r2 = await asyncio.gather(
            client.post("/synthesize", json={"text": "One", "language": "English"}),
            client.post("/synthesize", json={"text": "Two", "language": "English"}),
        )
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert max_active == 1
