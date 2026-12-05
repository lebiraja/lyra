"""Tests for scripts/soak.py with an injected fake WebSocket client."""

from __future__ import annotations

import asyncio
import json
import sys
import wave
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.api.protocol import BinaryTag, pack_binary_frame, unpack_binary_frame  # noqa: E402
from scripts.bench.run import eval_g0h, eval_s1  # noqa: E402
from scripts.soak import SoakTurnScript, main, run_soak  # noqa: E402


class FakeWsClient:
    """Fake protocol v4 WebSocket server for soak tests."""

    def __init__(self) -> None:
        self.sent: list[str | bytes] = []
        self.closed = False
        self._queue: asyncio.Queue[str | bytes] = asyncio.Queue()
        self._mic_frames_seen = 0

    async def send(self, data: str | bytes) -> None:
        self.sent.append(data)
        if isinstance(data, bytes):
            frame = unpack_binary_frame(data)
            assert frame.tag == BinaryTag.MIC_PCM16
            self._mic_frames_seen += 1
            if self._mic_frames_seen == 2:
                await self._emit_reply("turn-wav", "heard wav")
            return

        msg = json.loads(data)
        if msg["type"] == "hello":
            assert msg["protocol"] == 4
            await self._queue.put(json.dumps({"type": "session", "session_id": "s1", "profile_version": 1}))
        elif msg["type"] == "user_text":
            await self._emit_reply("turn-text", "heard text")

    async def _emit_reply(self, turn_id: str, text: str) -> None:
        await self._queue.put(pack_binary_frame(BinaryTag.TTS_PCM16, 0, b"\x00\x00" * 80, turn_hash=42))
        await self._queue.put(json.dumps({"type": "trace", "turn_id": turn_id, "stages": {"asr_ms": 120}}))
        await self._queue.put(json.dumps({"type": "assistant_done", "turn_id": turn_id, "text": text, "route": "reflex"}))

    async def recv(self) -> str | bytes:
        return await self._queue.get()

    async def close(self) -> None:
        self.closed = True


def _write_wav(path: Path, duration_s: float = 0.2) -> None:
    n_frames = int(16000 * duration_s)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * n_frames)


@pytest.mark.asyncio
async def test_run_soak_wav_and_text_feeds_s1_and_g0h(tmp_path: Path):
    wav_path = tmp_path / "sample.wav"
    _write_wav(wav_path, duration_s=0.2)  # 2 x 100ms chunks

    ws = FakeWsClient()
    turns = [
        SoakTurnScript(kind="wav", value=str(wav_path), pause_after_s=0.0),
        SoakTurnScript(kind="text", value="Hello Lyra", pause_after_s=0.0),
    ]
    report = await run_soak(
        ws,
        turns,
        duration_s=5.0,
        sample_interval_s=0.05,
        sampler=lambda: (3800.0, 5120.0),
        max_turns=2,
    )

    assert ws.closed is True
    assert len(report.turns) == 2
    assert [t.turn_id for t in report.turns] == ["turn-wav", "turn-text"]
    assert all(t.first_audio_ms is not None and t.first_audio_ms >= 0 for t in report.turns)
    assert len(report.vram_samples_mb) >= 1

    # Verify compatibility with s1 and g0h gates
    s1_res = eval_s1([t.first_audio_ms for t in report.turns if t.first_audio_ms is not None])
    g0h_res = eval_g0h(report.vram_samples_mb, report.ram_avail_samples_mb)
    assert s1_res.passed is True
    assert g0h_res.passed is True


def test_soak_dry_run_cli(tmp_path: Path):
    out = tmp_path / "soak.json"
    rc = main(["--dry-run", "--out", str(out)])
    assert rc == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert len(data["turns"]) == 2
    assert len(data["vram_samples_mb"]) >= 1
