# Architecture review R2: Real-time voice path: WebRTC, turn-taking, latency, GPU engine

**Reviewed:** `docs/v4/system-design.md` at commit 5db2dc3 · **Reviewer:** Antigravity worker, model `gemini-4-hydrogen-high`, run `20261207-104146-283b` task `r2-realtime` (2m27s) · **Date:** 2026-12-07
**Brief:** review the whole design, deepest on: real-time voice path: webrtc, turn-taking, latency, gpu engine. Positives, negatives, issues with severity, weak points, missing pieces.
**Status:** raw reviewer output, unedited. Triage and responses: [triage.md](triage.md).

> Reviewed docs/v4/system-design.md and docs/v4/diagrams/system-architecture.svg against existing v4 pipeline, engine, and compose code, focusing on WebRTC transport, turn-taking, interruptions, latency, and GPU scheduling. Found four critical breakages (bridge-to-host networking, unbudgeted brain-local VRAM, epoch-vs-resume interruption race, and missing RTP playback/flush correlation) plus several major/minor contradictions and latency gaps.

1) Positives
- core/engine/edge split (D-60) isolates ML crashes and retires pipeline.py/ws.py debt.
- turn_epoch (§5.2) + single SQLite WAL writer (§5.1, §9) eliminate stale-token/DB-lock races.
- Browser MediaPipe + single-JPEG look (§10) keeps pixels local.

2) Negatives
- Contradictions (§4/§5.3/§6/§11, system-architecture.py) on networking, auth, TurnDetector, brain-local VRAM.
- Sequential Tamil ASR + 700 ms silence + sentence TTS breaches S1 (1.8 s median).

3) Issues and breakages
- [Critical, §4/§4.1] edge (bridge lyra) cannot reach core (host, 127.0.0.1:2324), breaking /api, /rtc, /ws. Fix: edge on host or core on bridge/host.docker.internal.
- [Critical, §6/§13 F1] brain-local (llama.cpp, ~3.2 GB) bypasses engine VRAM ledger (§6): Whisper (1.5 GB) + Indic-Mio (1.7 GB) + brain-local > 6 GB, causing CUDA OOM on failover/G11. Fix: manage via engine or unload GPU models.
- [Critical, §5.2/§5.4] Interrupt bumps turn_epoch, dropping queued AudioOut/Sentence frames and breaking §5.4 resume; 400 ms barge-in + 1.5 s Hear wait adds 1.9 s dead air; 1.5 s aec_warmup blocks short replies. Fix: pause AudioOut before epoch++; cut aec_warmup.
- [Critical, §5.3/§11.2] WebRTC RTP lacks turn_id/seq for playback marks (spoken_text); jitter buffers outlive AudioOut flush. Fix: audio_stop on control; RTP timestamps.
- [Major, §5.3/§6] §5.3 puts TurnDetector in core, §6 in engine (/turn). SileroVAD needs 32 ms (vad.py:10), not 20 ms; OnnxSmartTurnModel.predict (turn_detect.py:60) runs 8 s audio per pause frame (30 Hz HTTP saturates CPU). Fix: core executor, 150 ms stride.
- [Major, §5.3] AudioOut omits 24 kHz (pcm.py:10) -> 48 kHz Opus resampling and Piper rate switches. Fix: explicit resampler.
- [Major, §11.1/§15] :2000 port (docker-compose.v4.yml:48) leaks localhost auto-pair to LAN; system-architecture.py:60 checks tokens in edge without lyra.db. Fix: bind 127.0.0.1:2000; auth in core.
- [Minor, §11.2/§13] mic_lost (F19), hello.takeover (§5.6) missing from §11.2; control/keyframe channels race. Fix: unify schemas; one channel.

4) Weak points and risky assumptions
- Tamil latency (~2.8 s+): 700 ms silence + Whisper + CPU IndicConformer (indic_conformer.py:32) + retrieval + API TTFT + sentence TTS.
- EagerEndOfTurn (§5.4) still queues batch CUDA ASR (§6) ahead of real turns.
- Single CUDA engine breaks F7: VLM OOM poisons CUDA context.
- remember mutates core_blocks (§8), invalidating §7.3 frozen block-2 cache.
- aiortc host ICE stalls on multi-NIC/firewall Linux.

5) Missing pieces
- POST /ser (emotion2vec+) missing from §5.3 pipeline/deadlines.
- Mid-session Bluetooth AEC changes never refresh hello.aec.
- Indic-Mio streaming (tts_service/engine.py:250) and HTTP abort on barge-in.
- FTS5 trigram behavior on Tamil combining marks (§8).
