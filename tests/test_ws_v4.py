"""WebSocket protocol v4 handshake, projection and binary framing (plan §13)."""

from contextlib import asynccontextmanager

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api import ws
from backend.api.protocol import BinaryTag, unpack_binary_frame, turn_id_hash
from backend.core.brain.adapter import BrainLLM
from backend.core.pipeline import LatencyStats
from backend.db import Database
from backend.memory.context_assembler import HistoryContextAssembler
from tests.conftest import FakePersonaRegistry, FakeSTT, FakeTTS
from tests.fakes_brain import FakeBrain


class FakeVAD:
    def reset(self):
        pass

    def prob(self, frame):
        return 0.0


def _next(conn):
    """One server event: ('json', dict) | ('bytes', bytes) | ('close', code)."""
    import json

    m = conn.receive()
    if m["type"] == "websocket.close":
        return "close", m.get("code")
    if m.get("bytes") is not None:
        return "bytes", m["bytes"]
    return "json", json.loads(m["text"])


def make_app(tmp_path, brain=None):
    @asynccontextmanager
    async def lifespan(app):
        app.state.store = Database(tmp_path / "ws.db")
        await app.state.store.connect()
        app.state.context_assembler = HistoryContextAssembler(app.state.store, 400)
        yield
        await app.state.store.close()

    app = FastAPI(lifespan=lifespan)
    app.state.llm = BrainLLM(brain or FakeBrain(chunks=["Sure thing. ", "Anytime."]))
    app.state.stt, app.state.tts = FakeSTT(), FakeTTS()
    app.state.personas = FakePersonaRegistry()
    app.state.stats = LatencyStats()
    app.state.ser = None
    app.state.fer = None
    app.state.memory_extractor = None
    app.state.memory_consolidator = None
    app.state.make_vad = lambda: FakeVAD()
    app.include_router(ws.router)
    return app


def _until(conn, type_, limit=60):
    seen = []
    for _ in range(limit):
        kind, val = _next(conn)
        seen.append((kind, val))
        if kind == "json" and val["type"] == type_:
            return val, [v for k, v in seen if k == "json"]
        if kind == "close":
            break
    raise AssertionError(f"never saw {type_}: {seen}")


def test_hello_starts_session_and_text_turn_is_v4_shaped(tmp_path):
    with TestClient(make_app(tmp_path)) as client, client.websocket_connect("/ws/chat") as conn:
        conn.send_json({"type": "hello", "protocol": 4, "camera": False, "lang_pin": "auto"})
        session, _ = _until(conn, "session")
        assert session["profile_version"] == 0 and session["session_id"]
        conn.send_json({"type": "user_text", "text": "hello"})
        done, seen = _until(conn, "assistant_done")
        assert done["route"] == "reflex" and done["turn_id"]
        for m in seen:  # only protocol-v4 types and fields are ever sent
            assert m["type"] in {"session", "state", "assistant_delta", "assistant_done", "user_transcript", "route"}
            assert "language_probability" not in m


def test_tts_audio_is_a_tagged_0x02_frame_with_turn_hash(tmp_path):
    with TestClient(make_app(tmp_path)) as client, client.websocket_connect("/ws/chat") as conn:
        conn.send_json({"type": "hello", "protocol": 4})
        _until(conn, "session")
        conn.send_json({"type": "user_text", "text": "hi"})
        frames = []
        for _ in range(60):
            kind, val = _next(conn)
            if kind == "bytes":
                frames.append(val)
            elif kind == "json" and val["type"] == "assistant_done":
                done_turn = val["turn_id"]
                break
        assert frames, "expected audio frames"
        f = unpack_binary_frame(frames[0])
        assert f.tag == BinaryTag.TTS_PCM16 and f.seq == 1 and f.turn_hash == turn_id_hash(done_turn)


def test_wrong_protocol_version_closes_4400(tmp_path):
    with TestClient(make_app(tmp_path)) as client, client.websocket_connect("/ws/chat") as conn:
        conn.send_json({"type": "hello", "protocol": 3})
        kind, err = _next(conn)
        assert err["code"] == "protocol_mismatch"
        assert _next(conn) == ("close", 4400)


def test_second_tab_takes_over_first(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        with client.websocket_connect("/ws/chat") as first:
            first.send_json({"type": "hello", "protocol": 4})
            _until(first, "session")
            with client.websocket_connect("/ws/chat") as second:
                second.send_json({"type": "hello", "protocol": 4})
                _until(second, "session")
                code = None
                for _ in range(5):
                    kind, val = _next(first)
                    if kind == "close":
                        code = val
                        break
                assert code == 4409


def test_v3_clients_still_work(tmp_path):
    with TestClient(make_app(tmp_path)) as client, client.websocket_connect("/ws/chat") as conn:
        conn.send_json({"type": "set_session", "session_id": None, "persona": "plain"})
        session, _ = _until(conn, "session")
        assert session["persona"] == "plain"


def test_ping_pong(tmp_path):
    with TestClient(make_app(tmp_path)) as client, client.websocket_connect("/ws/chat") as conn:
        conn.send_json({"type": "hello", "protocol": 4})
        _until(conn, "session")
        conn.send_json({"type": "ping", "t": 7})
        pong, _ = _until(conn, "pong")
        assert pong["t"] == 7
