# Architecture review R1: Overall soundness, boundaries, failure handling

**Reviewed:** `docs/v4/system-design.md` at commit 5db2dc3 · **Reviewer:** Antigravity worker, model `gemini-4-hydrogen-high`, run `20261207-104146-283b` task `r1-overall` (3m35s) · **Date:** 2026-12-07
**Brief:** review the whole design, deepest on: overall soundness, boundaries, failure handling. Positives, negatives, issues with severity, weak points, missing pieces.
**Status:** raw reviewer output, unedited. Triage and responses: [triage.md](triage.md).

> Reviewed docs/v4/system-design.md and docs/v4/diagrams/system-architecture.svg for architectural soundness, component boundaries, and failure handling. Found four critical breakages (Docker bridge-to-host networking, 6GB VRAM OOM on brain-local failover, epoch bump breaking false-interruption resume, and lossy Archive event bus) plus five major/minor design gaps.

1) Positives
- `core`/`engine` split (§4, D-60) isolates CUDA OOMs; `core` restarts fast.
- `Frame.turn_epoch` (§5.2) stops late-token leaks without cancellation races.
- Pure `domain/` (§5.1), single DB writer+WAL (§9), archive-as-truth (§8) prevent locks, allow rebuilds.
- WebRTC (D-58) + 8k prompt (§7.3) give AEC and local parity.

2) Negatives
- `edge` (bridge) ↔ `core` (host) networking fails on Linux Docker (§4.1).
- `brain-local` failover breaks 6GB VRAM cap and single-GPU-owner rule (§1, §6, F1).
- `SER`, `Turn`, `PlaybackMarks`, false-interruption resume have broken plumbing.

3) Issues and breakages
- Critical (§4/§4.1/§11.1): `core` (`host`, `127.0.0.1:2324`) is unreachable from `edge` (`bridge`), where `127.0.0.1` is `edge`; `0.0.0.0` exposes `core` on LAN and breaks `localhost:2000` auto-pair. Fix: run `edge` on `host` (or bind `core` to bridge gateway), verify proxy headers.
- Critical (§4/§6/§13 F1): `brain-local` (4B, ~3.5GB) bypasses `engine` VRAM ledger while Whisper (1.5GB)+Indic-Mio (1.7GB)+unlisted IndicConformer crowd the 6141MiB RTX 4050 (`docs/v4/plan.md:101`); failover OOMs. Fix: unload `engine` GPU models (CPU TTS) before `brain-local`.
- Critical (§5.2/§5.4): `Interrupt` bumps `turn_epoch` (dropping old frames), breaking false-interruption resume. Fix: split `PauseSpeech`/`ResumeSpeech` from `epoch++`.
- Critical (§5.5/§8): Bounded bus drops full queues, yet `Archive` subscribes via it—losing turns. Fix: write Archive directly outside bus.
- Major (§5.1/§5.3/§6): `ports/` and `docs/v4/diagrams/system-architecture.svg` omit `TurnPort`/`SerPort`; `POST /ser` lacks a §5.3 caller. Fix: add ports; call `SER` beside `Hear`.
- Major (§5.3/§11.2): Client `playback` (`seq`) marks aren't observable on Opus tracks and hang `spoken_text` on F15 drops. Fix: compute `spoken_text` from paced `AudioOut` frames.
- Major (§7.2/§5.4): `EagerEndOfTurn` fires `ToolRunner` side effects pre-confirmation; reflex tokens before `think` double-speak. Fix: disable tools during speculation; gate TTS on tool intent.
- Major (§4/§11.1): `docs/v4/diagrams/system-architecture.py:60` puts `Device-token check` in Caddy (`edge`), contradicting F30 (`core`). Fix: check in `core` or `forward_auth`.
- Minor (§7.1/§7.3/§8): `backend/core/brain/egress.py:17,95` rejects `tool` role/keys; `remember` editing `core_blocks` busts cache. Fix: extend `egress.py`; freeze `core_blocks` per session.

4) Weak points & risky assumptions
- 1.5s AEC warmup + 400ms min-interruption (§5.4) blocks barge-in ~1.9s.
- Caddy `tls internal` on `.local` (§11.1) needs phone CA install/mDNS.
- `aiortc`, Silero ONNX, `VACUUM INTO` on `core` loop risk `AudioOut` jitter.
- F24 (`source_turn_id`) misses memory/`look` injection; F23 brain check hurts S1/fails offline.

5) Missing pieces
- `forget` purge for `audio_clips`, `core_blocks`, `episodes`, `data/traces/*.jsonl` (§8, §14).
- Same-device reconnect (`takeover: false` before ICE timeout) lockout (§5.6).
- Bundled canned audio in `core` if `engine` TTS fails (D-66, F6).
- Multi-turn `forget` confirmation state (§7.2).
