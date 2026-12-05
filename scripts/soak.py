"""30-minute soak driver for Lyra v4 WebSocket protocol (plan §19, §20.2).

Connects via protocol v4 (`backend/api/protocol.py`), plays scripted WAV (0x01
mic frames) and `user_text` turns, samples VRAM (nvidia-smi) and RAM (free)
every 5 s, records per-turn first-audio latency and trace stages, and emits JSON
consumed by `scripts/bench/run.py s1` and `g0h`.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import subprocess
import time
import wave
from pathlib import Path
from typing import Any, Callable, Protocol

from pydantic import BaseModel, Field

from backend.api.protocol import (
    BinaryTag,
    HelloMessage,
    UserTextMessage,
    pack_binary_frame,
    unpack_binary_frame,
)
from scripts.bench.run import parse_free_ram_avail_mb, parse_nvidia_smi_vram_mb


class WsClientLike(Protocol):
    """Minimal async WebSocket interface (matches `websockets` client)."""

    async def send(self, data: str | bytes) -> None: ...
    async def recv(self) -> str | bytes: ...
    async def close(self) -> None: ...


ResourceSampler = Callable[[], tuple[float | None, float | None]]


class SoakTurnScript(BaseModel):
    """One scripted turn in a soak run (either a WAV file or user_text)."""

    kind: str  # "wav" | "text"
    value: str
    pause_after_s: float = 0.5


class SoakTurnRecord(BaseModel):
    turn_index: int
    kind: str
    turn_id: str | None = None
    first_audio_ms: float | None = None
    total_ms: float
    stages: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None


class SoakReport(BaseModel):
    ws_url: str
    started_at: str
    ended_at: str
    duration_s: float
    vram_samples_mb: list[float] = Field(default_factory=list)
    ram_avail_samples_mb: list[float] = Field(default_factory=list)
    turns: list[SoakTurnRecord] = Field(default_factory=list)


def default_resource_sampler() -> tuple[float | None, float | None]:
    """Sample GPU VRAM used (MiB) via nvidia-smi and available RAM (MiB) via free -m."""
    vram: float | None = None
    ram: float | None = None
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            text=True,
            timeout=3,
        )
        vals = parse_nvidia_smi_vram_mb(out)
        if vals:
            vram = vals[0]
    except (OSError, subprocess.SubprocessError):
        vram = None

    try:
        out = subprocess.check_output(["free", "-m"], text=True, timeout=3)
        vals = parse_free_ram_avail_mb(out)
        if vals:
            ram = vals[0]
    except (OSError, subprocess.SubprocessError):
        ram = None
    return vram, ram


def load_pcm16_chunks(wav_path: Path, chunk_ms: int = 100) -> list[bytes]:
    """Read a 16 kHz mono int16 WAV into fixed-size PCM byte chunks."""
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        if ch != 1 or sw != 2:
            raise ValueError(f"Expected mono int16 WAV, got ch={ch}, sw={sw}")
        frames_per_chunk = max(1, int(sr * chunk_ms / 1000))
        chunks: list[bytes] = []
        while True:
            data = wf.readframes(frames_per_chunk)
            if not data:
                break
            chunks.append(data)
        return chunks


async def _send_turn_and_wait(
    ws: WsClientLike,
    turn: SoakTurnScript,
    turn_index: int,
    seq_start: int,
    *,
    turn_timeout_s: float = 30.0,
) -> tuple[SoakTurnRecord, int]:
    seq = seq_start
    if turn.kind == "wav":
        chunks = load_pcm16_chunks(Path(turn.value))
        for chunk in chunks:
            await ws.send(pack_binary_frame(BinaryTag.MIC_PCM16, seq, chunk))
            seq += 1
        eos_t = time.monotonic()
    else:
        await ws.send(UserTextMessage(text=turn.value).model_dump_json())
        eos_t = time.monotonic()

    first_audio_ms: float | None = None
    turn_id: str | None = None
    stages: dict[str, Any] = {}
    error: str | None = None

    deadline = eos_t + turn_timeout_s
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            error = "turn_timeout"
            break
        try:
            msg = await asyncio.wait_for(ws.recv(), timeout=remaining)
        except asyncio.TimeoutError:
            error = "turn_timeout"
            break

        if isinstance(msg, bytes):
            frame = unpack_binary_frame(msg)
            if frame.tag == BinaryTag.TTS_PCM16 and first_audio_ms is None:
                first_audio_ms = round((time.monotonic() - eos_t) * 1000.0, 2)
            continue

        payload = json.loads(msg)
        mtype = payload.get("type")
        if mtype == "trace":
            turn_id = payload.get("turn_id", turn_id)
            stages = payload.get("stages", {})
        elif mtype == "assistant_done":
            turn_id = payload.get("turn_id", turn_id)
            break
        elif mtype == "error":
            error = f"{payload.get('code', 'error')}: {payload.get('message', '')}"
            break

    total_ms = round((time.monotonic() - eos_t) * 1000.0, 2)
    return (
        SoakTurnRecord(
            turn_index=turn_index,
            kind=turn.kind,
            turn_id=turn_id,
            first_audio_ms=first_audio_ms,
            total_ms=total_ms,
            stages=stages,
            error=error,
        ),
        seq,
    )


async def run_soak(
    ws: WsClientLike,
    turns: list[SoakTurnScript],
    *,
    ws_url: str = "ws://127.0.0.1:2324/ws",
    duration_s: float = 1800.0,
    sample_interval_s: float = 5.0,
    sampler: ResourceSampler = default_resource_sampler,
    turn_timeout_s: float = 30.0,
    max_turns: int | None = None,
) -> SoakReport:
    """Execute scripted turns in a loop until duration_s or max_turns is reached."""
    if not turns:
        raise ValueError("turns must not be empty")

    started_at = dt.datetime.now(dt.timezone.utc).isoformat()
    start_mono = time.monotonic()
    vram_samples: list[float] = []
    ram_samples: list[float] = []
    records: list[SoakTurnRecord] = []

    vram0, ram0 = sampler()
    if vram0 is not None:
        vram_samples.append(vram0)
    if ram0 is not None:
        ram_samples.append(ram0)

    stop_event = asyncio.Event()

    async def _sample_loop() -> None:
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=sample_interval_s)
            except asyncio.TimeoutError:
                vram, ram = sampler()
                if vram is not None:
                    vram_samples.append(vram)
                if ram is not None:
                    ram_samples.append(ram)

    sample_task = asyncio.create_task(_sample_loop())
    try:
        await ws.send(HelloMessage().model_dump_json())
        # Expect initial session message (or skip if fake starts immediately)
        hello_resp = await asyncio.wait_for(ws.recv(), timeout=5.0)
        if isinstance(hello_resp, str):
            data = json.loads(hello_resp)
            if data.get("type") not in ("session", "state"):
                raise RuntimeError(f"Unexpected hello response: {data}")

        seq = 1
        idx = 0
        while (time.monotonic() - start_mono) < duration_s:
            if max_turns is not None and idx >= max_turns:
                break
            turn = turns[idx % len(turns)]
            rec, seq = await _send_turn_and_wait(
                ws, turn, idx, seq, turn_timeout_s=turn_timeout_s
            )
            records.append(rec)
            idx += 1
            if turn.pause_after_s > 0 and (time.monotonic() - start_mono) < duration_s:
                if max_turns is None or idx < max_turns:
                    await asyncio.sleep(turn.pause_after_s)
    finally:
        stop_event.set()
        await sample_task
        await ws.close()

    ended_at = dt.datetime.now(dt.timezone.utc).isoformat()
    return SoakReport(
        ws_url=ws_url,
        started_at=started_at,
        ended_at=ended_at,
        duration_s=round(time.monotonic() - start_mono, 3),
        vram_samples_mb=vram_samples,
        ram_avail_samples_mb=ram_samples,
        turns=records,
    )


class _DryRunWs:
    """In-memory fake WebSocket for `--dry-run`."""

    def __init__(self) -> None:
        self._queue: asyncio.Queue[str | bytes] = asyncio.Queue()

    async def send(self, data: str | bytes) -> None:
        if isinstance(data, str):
            msg = json.loads(data)
            if msg.get("type") == "hello":
                await self._queue.put(json.dumps({"type": "session", "session_id": "dry", "profile_version": 1}))
            elif msg.get("type") == "user_text":
                await self._queue.put(pack_binary_frame(BinaryTag.TTS_PCM16, 0, b"\x00\x00" * 160, turn_hash=1))
                await self._queue.put(json.dumps({"type": "trace", "turn_id": "t-dry", "stages": {"dry_run": True}}))
                await self._queue.put(json.dumps({"type": "assistant_done", "turn_id": "t-dry", "text": "ok", "route": "reflex"}))

    async def recv(self) -> str | bytes:
        return await self._queue.get()

    async def close(self) -> None:
        return None


def _default_turns(wav_dir: Path | None) -> list[SoakTurnScript]:
    turns: list[SoakTurnScript] = []
    if wav_dir and wav_dir.exists():
        for p in sorted(wav_dir.glob("*.wav")):
            turns.append(SoakTurnScript(kind="wav", value=str(p), pause_after_s=0.5))
    if not turns:
        turns = [
            SoakTurnScript(kind="text", value="Hey Lyra, quick check-in.", pause_after_s=0.2),
            SoakTurnScript(kind="text", value="வணக்கம், எல்லாம் சரியா இருக்கா?", pause_after_s=0.2),
        ]
    return turns


async def _run_live(args: argparse.Namespace) -> SoakReport:
    turns = _default_turns(args.wav_dir)
    if args.dry_run:
        return await run_soak(
            _DryRunWs(),
            turns,
            ws_url="dry-run://local",
            duration_s=10.0,
            sample_interval_s=1.0,
            sampler=lambda: (3500.0, 6000.0),
            max_turns=len(turns),
        )

    import websockets  # noqa: PLC0415

    async with websockets.connect(args.ws_url) as ws:
        return await run_soak(
            ws,
            turns,
            ws_url=args.ws_url,
            duration_s=args.duration_s,
            sample_interval_s=args.sample_interval_s,
            max_turns=args.max_turns,
        )


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Lyra v4 30-minute WebSocket soak driver.")
    p.add_argument("--ws-url", default="ws://127.0.0.1:2324/ws")
    p.add_argument("--duration-s", type=float, default=1800.0)
    p.add_argument("--sample-interval-s", type=float, default=5.0)
    p.add_argument("--max-turns", type=int, default=None)
    p.add_argument("--wav-dir", type=Path, default=None, help="Optional directory of 16 kHz mono WAVs.")
    p.add_argument("--out", type=Path, default=Path("eval/soak-latest.json"))
    p.add_argument("--dry-run", action="store_true", help="Run a local in-memory dry-run without network/GPU.")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    report = asyncio.run(_run_live(args))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
    print(f"soak complete: {len(report.turns)} turns, {len(report.vram_samples_mb)} samples -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
