# Lyra v4 hybrid: system design

**Status:** v1.1 (revised after five external reviews, [reviews/triage.md](reviews/triage.md)), 2026-12-07 · **Decisions:** D-58…D-67 · **Supersedes for structure:** `docs/v4/architecture.md` and the pipeline parts of `plan.md` §6. Model choices, gates and targets in `plan.md` and `hybrid-poc.md` still stand.
**Research:** [`../research/2026-12-architecture-patterns.md`](../research/2026-12-architecture-patterns.md).

Numbers marked [est] are estimates until a gate measures them.

---

## 1. What Lyra is, and the constraints that shape everything

Lyra is a bilingual (English, Tamil, Tanglish) voice companion for one person, Lebi. She listens, talks back in one consistent voice, can glance through the camera when asked, remembers everything said, and over time behaves like a friend: she mirrors his language and energy, follows up on things he mentioned, and speaks first when it makes sense.

| Constraint | Consequence |
|---|---|
| **One user** (Lebi), used from the laptop browser and his phone on the home LAN | No accounts. Devices are paired. Phone needs HTTPS for the mic. |
| **6 GB VRAM** laptop GPU | Every resident GPU model has a VRAM line item. One process owns the GPU and schedules it. |
| **Hybrid brain**: an API (Gemini, OpenAI-compatible) now, a local 4B model later (gate G11, **hard requirement**) | Design for the weakest brain: ~8k context, tool calling, no audio/image input. API extras sit behind capability flags. |
| **Everything else local**: ASR, voice, vision, emotion, embeddings, storage | Only brain request text leaves the machine (egress rules, `hybrid-poc.md` §7). |
| **Spoken output** | No markdown, emojis or lists reach the TTS. Replies are short. |
| **Fail gracefully and honestly** | Every component can be down; Lyra says so in her own voice and the UI shows which part. |

## 2. What is wrong with the current code

| # | Problem | Where | Effect |
|---|---|---|---|
| A1 | `ConversationPipeline` does transport, turn-taking, ASR, brain, TTS, persistence, memory, emotion and greetings | `backend/core/pipeline.py` (780 lines) | Every feature touches it; races hide in the shared `_busy` flag. |
| A2 | State poked in from outside | `backend/api/ws.py:210-228` sets `pipeline.companion`, `.memory`, `.on_look`, reads `pipeline._busy` | No contract; the order of setup matters silently. |
| A3 | Two memory systems live side by side | v3 `extractor.py`, `retriever.py`, `consolidator.py`, `context_assembler.py`, `neo4j_store.py` next to v4 `services.py`, `search.py`, `knowledge.py` | Two writers, two prompt builders, 29 tables. |
| A4 | Two protocols in one handler | `ws.py` v3 and v4 paths, `to_v4()` projection | Twice the cases, half tested. |
| A5 | Built but not wired | `core/hear.py`, `core/turn_detect.py` (Smart Turn), `core/canned.py`, `memory/rebuild.py` | Code we pay for without the benefit. |
| A6 | No echo cancellation | raw PCM over WebSocket | Barge-in is headphones-only; on speakers Lyra hears herself. |
| A7 | ML and app in one process | `backend/main.py` loads Whisper, Kokoro, Piper, SER, FER, VLM | A model crash or OOM kills every session; a restart reloads ~2 GB. |
| A8 | Brain actions by text tags | `core/brain/tags.py` (`[think]`, `[look]`) | Missed or malformed tags change behaviour; every new action needs parser work. |
| A9 | Seven settings classes, some duplicated keys | `backend/config.py` | Unclear source of truth; easy to misconfigure. |
| A10 | Global `app.state.active_ws` for takeover | `ws.py` | One device at a time, by accident rather than design. |
| A11 | No per-turn trace | timing scattered in stages | Latency regressions are invisible. |

Most *domain* code from the v4 tracks is sound and is kept: `brain/` (egress, breaker, providers), `memory/` v4 (archive, knowledge, search, jobs), `percept.py`, `glance.py`, `style.py`, `mood.py`, `relationship.py`, `initiative.py`, `canned.py`, `resilience.py`. The redesign is mainly about **structure**: who owns what, how they talk, and how failure is handled.

## 3. Decisions (to append to `DECISIONS.md`)

| ID | Decision | Why |
|---|---|---|
| D-58 | **WebRTC for audio** (aiortc, peer-to-peer, no media server). Control on a data channel. A WebSocket stays for text-only clients and tests. `edge` and `core` both use host networking (§4.1). | Browser echo cancellation, Opus, jitter buffer. Enables barge-in on laptop speakers. |
| D-59 | **Own small frame pipeline**, modelled on Pipecat and LiveKit; no framework dependency. | Full control of Tamil routing, VRAM scheduling and the swap-back; small enough to own. |
| D-60 | **Three runtime processes**: `edge` (Caddy, TLS, static UI), `core` (sessions, brain, memory; no ML deps), `engine` (all local models, GPU scheduler). Optional `brain-local` (llama.cpp) for the swap. | Model crashes don't kill sessions; core restarts in < 2 s [est]; GPU has one owner. |
| D-61 | **SQLite + sqlite-vec + FTS5, single writer, Neo4j dropped.** Facts are bi-temporal (Graphiti style). v3 memory tables are migrated and removed. | One file, fully local, easy backup; one user doesn't need a server DB. |
| D-62 | **Brain actions are tool calls**; only `[mood:x]` stays an inline tag. | Robust, typed, works on Gemini and on Gemma/Qwen local models. |
| D-63 | **Design for the local brain**: 8k context budget, ≤ 3 tool steps, no image/audio to the brain. API-only features behind `BrainCapabilities`. | G11 is a hard requirement. |
| D-64 | **UI: abstract orb + transcript**, mobile-first PWA, replaces the Marginalia voice line. | Lebi's choice; one surface for laptop and phone. |
| D-65 | **LAN access with device pairing**: Caddy internal CA for HTTPS, a QR one-time code pairs a device and issues a device token in an HttpOnly cookie; the laptop pairs once with an on-screen confirm. | Phone mic needs a secure context; nothing on the LAN should talk to Lyra unpaired. |
| D-66 | **Graceful degradation**: Lyra keeps listening and answers in her own voice from pre-rendered canned lines when the brain is down. Local-brain failover only in engine profile L (§6.1). | Lebi's choice; S7. |
| D-67 | **Review revisions (v1.1)**: interruption split into pause/confirm, durable archive writes outside the bus, engine VRAM profiles, cookie device auth with no silent auto-pair, tools held during speculation, VAD/Smart Turn in `core`. | Five reviews, [triage](reviews/triage.md). |

## 4. System overview

![Lyra v4 system architecture](diagrams/system-architecture.svg)

Diagram source: `diagrams/system-architecture.py` (regenerate the SVG/PNG after changes).

```
 Laptop browser ─┐                                    ┌──────────────── engine (GPU) ───────────────┐
 Phone (LAN) ────┤  HTTPS / WebRTC                    │ ASR: Whisper large-v3-turbo + IndicConformer │
                 ▼                                    │ Profiles H/L · lazy models in child process │
         ┌──────────────┐  /api, /rtc, /ws   ┌──────┐ │ TTS: Indic-Mio (fallback Kokoro/Piper)       │
         │ edge (Caddy) │───────────────────▶│ core │─▶ Vision: SmolVLM2 (lazy) · SER: emotion2vec+   │
         │ TLS, static  │  WebRTC media goes │      │ │ Embeddings: multilingual-e5-small             │
         └──────────────┘  straight to core  │      │ │ GPU scheduler + VRAM ledger                   │
                                             │      │ └──────────────────────────────────────────────┘
                                             │      │──▶ Brain API (Gemini)  ← the ONLY egress
                                             │      │──▶ brain-local (llama.cpp, profile L, G11)
                                             └──┬───┘
                                                ▼
                                      data/lyra.db (SQLite, WAL) · data/audio (opt-in) · data/backups
```

| Service | Image | Network | Ports | Health | Notes |
|---|---|---|---|---|---|
| `edge` | Caddy + built SPA | **host** | `:443` (LAN), `127.0.0.1:2000` | `GET /healthz` | `tls internal`; static files, strict CSP, header hygiene (drops client `X-Forwarded-*`); proxies `/api`, `/rtc`, `/ws` to `127.0.0.1:2324`. **No auth here** (no DB). |
| `core` | Python 3.12, FastAPI, aiortc, onnxruntime (CPU); **no torch** | **host** (see §4.1) | `127.0.0.1:2324` HTTP, UDP ephemeral for WebRTC | `GET /api/health` | Sessions, auth, pipeline (incl. VAD + Smart Turn on CPU), brain, memory, jobs, DB writer. |
| `engine` | CUDA, torch, CTranslate2, ONNX | bridge `lyra`, published `127.0.0.1:2330` | 2330 | `GET /health` (per model) | All local models behind one internal API. |
| `brain-local` | llama.cpp server | bridge `lyra`, `127.0.0.1:2380` | 2380 | `/health` | Profile `local-brain`; only for G11 and failover. |

### 4.1 Why `edge` and `core` use host networking (deviation)

WebRTC sends media over UDP to whatever address ICE advertises. In a Docker bridge network `core` would advertise its container IP, which the phone can't reach, and `aiortc` has no port-range option to publish. Host networking on Linux makes ICE host candidates the laptop's LAN address.

`edge` must then also run on host networking: from a bridge container, `127.0.0.1` is the container itself, so it could not reach `core` on `127.0.0.1:2324`, and binding `core` to `0.0.0.0` would expose unauthenticated HTTP on the LAN past Caddy's TLS (review finding #1, 5/5 reviewers). So:

- `edge` binds `:443` (LAN, TLS) and `127.0.0.1:2000` (laptop only, plain HTTP).
- `core` binds `127.0.0.1:2324` for HTTP; only its WebRTC UDP sockets face the LAN.
- `engine` and `brain-local` stay on the bridge network, published on `127.0.0.1` only; `core` reaches them there.

This breaks the "services talk by network name" rule for `edge` and `core`; recorded in D-58. **Spike S-1** validates it first. Fallback: a `coturn` relay on the host, with long-term credentials, bound to the LAN interface only.

## 5. Inside `core`

### 5.1 Layers

```
transport/   WebRTC peer, data channel, WS fallback, signalling      (I/O only)
session/     Session (per conversation), Connection (per device), takeover, auth
pipeline/    frames, stages, turn manager, speech scheduler, observers
domain/      companion (mood, style, relationship), perception, initiative, persona,
             memory (archive, knowledge, retrieval, blocks), safety          (pure logic, no I/O)
ports/       BrainPort, HearPort, VoicePort, SeePort, EmbedPort, Clock, Store repos (Protocols)
adapters/    brain_openai, brain_llama, engine_client, sqlite repos, egress gate
jobs/        durable job queue + workers (extract, reflect, embed, profile, backup)
api/         REST routers, protocol schemas (Pydantic → generated Zod)
app.py       composition root: builds everything from Settings, nothing else does
```

Rules:
- `domain/` imports nothing from `transport/`, `adapters/` or FastAPI. It is tested with fakes and a fake clock.
- Only `app.py` constructs adapters. No module reads `settings` globally; settings are passed in.
- Only `adapters/brain_*` may open outbound network connections (checked by the existing egress allow-list test).
- One **DB writer task** owns all writes; readers use separate read connections. Fixes "database is locked" by construction. Its queue has **three priorities**: live (archive turns, tool writes) > jobs > maintenance. Backups (`VACUUM INTO`) run in a worker thread and never during a live turn.
- **Durable writes don't go through the event bus.** The archive of every turn, tool side effects and job enqueues are commands sent straight to the DB writer and awaited (they are small; the writer is never blocked by audio work).

### 5.2 Frames

```python
class Frame:            id, turn_epoch, created_at
class SystemFrame(Frame)   # never dropped: PauseSpeech, ResumeSpeech, ConfirmInterrupt, Cancel, UserStarted/StoppedSpeaking, AgentState, Error, Heartbeat
class DataFrame(Frame)     # dropped on interrupt: AudioIn, Transcript(partial|final), BrainToken, Sentence, AudioOut
class ControlFrame(Frame)  # dropped on interrupt: TurnStart, TurnEnd, ToolCall, ToolResult, Flush
```

- Every response belongs to a **turn epoch** (monotonic int). Only `ConfirmInterrupt` bumps the epoch; any `DataFrame`/`ControlFrame` with an older epoch is then discarded at the next stage boundary. `PauseSpeech` does **not** bump it: it stops `AudioOut` and keeps the queued sentences, so a false interruption can resume them (§5.4). This replaces ad-hoc task cancellation and makes "late tokens after interruption" impossible.
- Stages are async actors with a bounded inbox (`asyncio.Queue(maxsize)`), so backpressure is explicit. Audio frames that overflow are dropped and counted (metric), never block.

### 5.3 The pipeline

```
AudioIn(48k Opus→16k PCM) → VAD → TurnDetector ─┬─→ Hear(ASR, lang ID) ─→ TurnManager ─→ Responder ─→ Speaker ─→ AudioOut
                                               │                            ▲    │             │
                         Observers (trace) ◀───┴── every frame ─────────────┘    ▼             ▼
                                                                          ToolRunner      PlaybackMarks (from client)
```

| Stage | Input → output | Notes |
|---|---|---|
| **AudioIn** | RTP Opus 48 kHz → PCM16 16 kHz in 32 ms (512-sample) frames | aiortc decodes; resample once. Echo is already cancelled in the browser. Frame size matches Silero. |
| **VAD** | PCM → speech probability | Silero ONNX on a CPU executor in `core` (2 MB, < 1 ms per frame [est]); no IPC per frame. |
| **TurnDetector** | VAD + audio → `UserStarted/StoppedSpeaking`, `EagerEndOfTurn` | Runs in `core` (CPU executor, onnxruntime). Smart Turn v3 is evaluated **only at pauses** (VAD silence ≥ 200 ms), every 150 ms until it decides, on the last 8 s of audio. Strategy list: Smart Turn (EN) → silence endpointing (TA, 700 ms [est]) → hard max turn 45 s. The last turn's language picks the strategy; Tanglish uses Smart Turn with a longer silence floor. |
| **Hear** | utterance audio → `Transcript(final, lang, lang_prob, words)` + `VoiceAffect` | Engine calls `/asr` and `/ser` **in parallel** on the same utterance. Whisper turbo; IndicConformer only if Tamil confidence is low (`hear.py`, built). Drops known silence hallucinations. SER has a 300 ms deadline and never delays the reply. |
| **TurnManager** | user/agent states, transcripts → `Respond` / `PauseSpeech` / `ResumeSpeech` / `ConfirmInterrupt` | The only owner of turn state. See §5.4. |
| **Responder** | `Respond(turn)` → `Sentence` stream | Builds context (§7.3), streams the brain, runs tools, parses `[mood:x]`, segments sentences, normalises text for speech. |
| **Speaker** | `Sentence` → `AudioOut` | Engine TTS streaming; text transforms; holds queued sentences on `PauseSpeech`; cancels the engine stream on `ConfirmInterrupt`. |
| **AudioOut** | PCM → WebRTC audio track | Resamples TTS output (24 / 22.05 kHz) to 48 kHz, 20 ms frames, realtime-paced. Stops instantly on `PauseSpeech` and sends `audio_stop` so the client flushes its jitter buffer. **Computes `spoken_text`** from the frames actually sent, minus a jitter allowance (~120 ms [est]); WebRTC tracks carry no turn ids, so the client can't report this. |
| **Observers** | all frames (read-only) | Turn trace, metrics, event log. No stage measures its own latency. |

### 5.4 Turn-taking (TurnManager)

Two state machines, as in LiveKit:

- **UserState:** `listening → speaking → listening`, plus `away` after 15 s [est] of shared silence with no face present.
- **AgentState:** `idle → listening → thinking → speaking → listening`, plus `degraded`.

**Speech handles.** Everything Lyra says is a `SpeechHandle(priority, interruptible, source)`, scheduled by one `SpeechScheduler`:

| Priority | Source | Interruptible | Can preempt |
|---|---|---|---|
| 3 | crisis/safety line | no | everything |
| 2 | reply to the user | yes | 1, 0 |
| 1 | ack/filler ("hmm, let me look"), error lines | yes | 0 |
| 0 | initiative, greeting | yes | nothing; dropped if the user starts speaking |

**Interruption policy** (barge-in on, now that WebRTC cancels echo):
1. During `speaking`, user speech counts only after `min_interruption = 400 ms` [est] **and** not within `aec_warmup` of speech start (default 0.5 s; the real value comes from spike S-1).
2. A counted interruption sends `PauseSpeech`: audio stops at once, queued sentences are kept, the brain stream keeps running into a buffer. No epoch change yet.
3. If Hear returns no words within 1.2 s [est] → **false interruption**: `ResumeSpeech` continues from the next sentence.
4. If words arrive → `ConfirmInterrupt`: epoch++, queued sentences and in-flight engine `/tts` and `/see` requests are cancelled, and the archive stores `spoken_text` with `interrupted = true`.
5. Backchannels ("mm", "ஆமா", "ok") are recognised in step 3 and treated as false interruptions.

**Preemptive reply** (Pipecat speculation gate): on `EagerEndOfTurn` the Responder starts the brain request but the Speaker holds output; on `UserStoppedSpeaking` confirmed it releases, on resumed speech it discards. **No side effects while speculating:** the first tool call in a speculative reply waits for confirmation, so `remember`, `forget`, `set_reminder` and `look` never run for a turn that gets discarded. Gains ~200–400 ms [est] on plain replies. Off when the brain is in cost-capped mode.

**Away detection:** `UserState.away` after 15 s [est] of shared silence **and** either no face (only when the camera is on) or the tab hidden. With the camera off, face absence is never used.

**Echo guard fallback:** if the client reports `echoCancellation: false` (some Bluetooth or phone paths), TurnManager falls back to today's half-duplex guard (`ECHO_TAIL_S`).

### 5.5 Domain services and the event bus

Stages publish **domain events** on an in-process typed bus. Domain services subscribe; nothing calls them from inside the pipeline.

| Event | Published by | Subscribers |
|---|---|---|
| `UserTurnCompleted(turn_id, text, lang, signals)` | TurnManager | Archive, Companion (mood, style), Initiative (reset back-off), Jobs (extract) |
| `AgentTurnCompleted(turn_id, text, spoken_text, interrupted, mood)` | Speaker | Archive, Companion, OpenerRing |
| `PerceptUpdated(snapshot)` / `PerceptEvent(kind)` | Perception | Companion, Initiative, Archive (observations, text only) |
| `SessionStarted/Ended` | Session | Relationship, Jobs (consolidate), Initiative |
| `ComponentHealthChanged(component, state)` | Health monitor | Session (UI banner), Responder (failover), Speaker (canned) |

The bus is **best-effort**: fan-out to bounded queues; a slow subscriber never blocks the pipeline (it drops, logs and counts). Anything that must not be lost (the archive row, tool side effects, job enqueues) is written as a durable DB-writer command by the stage itself, before the event is published (§5.1). The "Archive" subscriber in the table above is that command, not a bus listener.

### 5.6 Sessions, connections and devices

- A **Session** is a conversation (persisted, `sessions` row). A **Connection** is one device's live link.
- One **active connection** at a time owns the mic and speaker. A new device (`hello` with `takeover: true`) takes over: the old connection gets `taken_over` and switches to read-only transcript view instead of being closed (fixes A10). Phone↔laptop hand-off keeps the same session.
- Reconnect within 60 s [est] resumes the same session and replays missed transcript lines; an interrupted reply is not re-spoken. A reconnect **from the same device token** replaces its stale connection immediately (no wait for the ICE timeout).
- The Session object lives in a `SessionRegistry` in core memory; nothing global like `app.state.active_ws`.

## 6. Inside `engine`

One process owns the GPU. It exposes a small internal HTTP API (plus streaming), never reachable from the LAN (`127.0.0.1` only).

| Endpoint | Model | Device | VRAM [est] | Loaded |
|---|---|---|---|---|
| `POST /asr` | Whisper large-v3-turbo int8 (+ IndicConformer TA on demand) | GPU | 1.3–1.5 GB | resident |
| `POST /tts` (stream) | Indic-Mio 0.6B (fallback Kokoro EN / Piper TA on CPU) | GPU | 1.3–1.7 GB | resident |
| `POST /see` | SmolVLM2-500M | GPU | 1.0–1.2 GB | **lazy**, unloaded after 10 min idle |
| `POST /ser` | emotion2vec+ base | CPU | 0 | resident |
| `POST /embed` | multilingual-e5-small | CPU | 0 | resident |
| `GET /health` | per-model state, VRAM used/free, queue depths | — | — | — |

**GPU scheduler.** One priority queue: `asr (live turn) > tts (live) > see (live) > asr (batch) > embed`. Live work preempts by ordering only (CUDA work isn't preemptible), so batch jobs are chunked small (≤ 200 ms of GPU time [est]).

**VRAM ledger.** Each model declares its budget; loading a lazy model first checks `free ≥ budget + 400 MB headroom`, else unloads the least-recently-used lazy model, else refuses with `503 vram` (core turns that into "I can't look right now"). Peak target ≤ 5.9 GB (S6).

**Warm-up.** On start the engine runs one dummy inference per resident model, then reports ready. Core shows "waking up" until then.

**Isolation.** Lazy models (the VLM) run in a child process of `engine`; a CUDA OOM or crash there kills only the child, not the resident ASR and TTS. **Cancellation:** every streaming endpoint aborts its GPU work when the HTTP request is closed (used by `ConfirmInterrupt`).

### 6.1 Engine profiles and the local brain

`brain-local` (llama.cpp) also needs GPU memory, so it is part of the VRAM plan, not outside it:

| Profile | Brain | GPU residents | When |
|---|---|---|---|
| **H** (default, POC) | API | Whisper + Indic-Mio + lazy VLM | now |
| **L** (swap-back, G11) | `brain-local` on GPU, its VRAM reserved in the ledger | Whisper + lazy VLM; **TTS on CPU** (Kokoro/Piper) or a smaller GPU TTS if G11 measurements allow | after G11 |

In profile H there is **no automatic failover to a GPU local brain**: it would not fit next to ASR and TTS. Brain-down behaviour is the canned, honest path (F1). Switching profiles is a restart with `ENGINE_PROFILE=L`.

## 7. Brain

### 7.1 Contract

```python
class BrainPort(Protocol):
    capabilities: BrainCapabilities   # tools, json_schema, prompt_cache, max_context, vision(False in POC)
    async def respond(self, request: BrainRequest) -> AsyncIterator[BrainEvent]: ...
        # BrainEvent = Token | ToolCall | Usage | Done | Error
    async def utility_json(self, messages, schema, *, purpose) -> dict: ...
    async def health(self) -> BrainHealth: ...
```

Adapters: `brain_openai` (Gemini OpenAI-compatible; also any OpenAI-compatible host), `brain_llama` (llama.cpp server). The egress gate wraps both: kill switch, egress log (sizes and hashes only), spend cap, circuit breaker (already built in `core/brain/`). **Change needed (M1):** `egress.py` today allows only `system/user/assistant` roles (`backend/core/brain/egress.py:17`); it must also validate tool definitions, `tool_calls` and `tool` result messages, while keeping the no-binary, no-vector checks.

### 7.2 Tools

| Tool | Args | Effect | Timeout | Ack line |
|---|---|---|---|---|
| `look` | `question` | client keyframe (≤ 600 ms wait; the browser refuses unless the user turned the camera on) → engine `/see` → text answer | 4 s | "one sec, let me look" |
| `recall` | `query`, `when?` | memory search (archive + facts) | 300 ms | none |
| `remember` | `fact`, `about` | writes a fact with `source_turn_id` (never a core block directly); visible at once as a `memory:` line, in the core blocks from the next session | 100 ms | none |
| `forget` | `what` | first call stores a pending-forget in the Session and Lyra asks to confirm; only the user's next turn saying yes executes it (enforced by the Session, not by the model) | 300 ms | asks to confirm |
| `set_reminder` | `text`, `when` | creates an open loop with `due_at` | 100 ms | none |
| `think` | `about` | re-runs the reply on the think model with a larger budget | 8 s | "hmm, let me think" |

Rules: ≤ 3 tool steps per turn; no tool runs during a speculative reply (§5.4); each tool call is idempotent by `(turn_id, step)`; if a tool needs > 800 ms the Speaker plays the ack immediately (priority 1) so the user never waits in silence; tool errors return a short text result to the brain ("camera is off") instead of failing the turn.

`[mood:x]` stays an inline tag in the first tokens; it sets TTS emotion and updates Lyra's PAD mood. Missing tag → mood from PAD state.

### 7.3 Prompt layout (cache-stable, fits 8k)

| Block | Content | Budget (tokens) [est] | Cached |
|---|---|---|---|
| 1 system | persona + rules + tool list | 1,200 | yes |
| 2 core blocks | *About Lebi* (profile), *About us* (relationship, nicknames, running jokes), *Lyra's life* (her own continuity) | 3 × 200 | yes (frozen per session) |
| 3 history | whole turns, newest kept, text only | ≤ 4,000 | append-only |
| 4 `<now>` + user turn | time, language, camera, perception, voice affect, mood, style target, retrieved memories | ≤ 450 | no |
| reply | | ≤ 400 (reflex), 1,200 (think) | |

Total ≤ 8k for the local brain; the API brain gets the same layout (cost and latency stay predictable). Long sessions: when history passes 85% of its budget the `summarize_history` job folds the oldest turns into one "earlier today" line, never cutting a turn. That rewrite costs one prompt-cache miss, which is accepted and logged. Core blocks (block 2) are frozen per session.

## 8. Memory

**The archive is the source of truth** (rule that bites). Everything else is a projection that can be rebuilt (`make memory-rebuild`).

| Tier | What | Written by | Read by |
|---|---|---|---|
| Archive | every turn verbatim, language, signals, `spoken_text`, interrupted | Archive subscriber (via DB writer) | search, jobs, export |
| Core blocks | 3 small texts always in the prompt | `profile` / `relationship` jobs only (projected from facts; refreshed between sessions) | prompt block 2 |
| Facts | subject–predicate–object, **bi-temporal** (`valid_from/valid_to`, `recorded_at/retracted_at`), confidence, `source_turn_id` | extract job (additive), reconcile job | `recall`, retrieval |
| Episodes | short summaries of a session or topic | consolidate job | retrieval |
| Open loops | things to follow up (exam Friday), `due_at`, follow-up count | extract job, `set_reminder` | initiative |
| Lyra-self | what Lyra said about herself | extract job | prompt block 2, consistency check |

**Retrieval** per turn (≤ 150 ms budget): FTS5 trigram (Tamil-safe) + sqlite-vec kNN + recency + importance, fused with reciprocal rank, filtered to current facts (`valid_to IS NULL AND retracted_at IS NULL`), top lines up to 180 tokens into `<now>`. If the embedder is down: lexical only (already works).

**Jobs** (durable table, at-least-once, idempotency key, exponential back-off, max 3 attempts as in `jobs.py`, paused while a turn is live; a brain outage pauses brain jobs instead of burning attempts): `extract` (after each turn, batched), `summarize_history` (§7.3), `reconcile` (contradictions → invalidate, never delete), `consolidate` (session end), `profile` (nightly), `reflect` (weekly insights), `embed` (idle), `backup` (nightly). Brain use is governed by `MEMORY_JOBS_BRAIN=api|local|off`.

**Forgetting.** "Forget that" → `forget` tool asks to confirm → soft delete (`deleted_at`) of the turn(s) and derived facts **and, in the same write, removal from FTS and vectors** (so search can never return them); core blocks are re-projected by a job, and audio clips and traces for those turns are deleted. Nightly backups still hold them until they age out (7 days); the UI says so. Export: one JSON/zip of everything.

## 9. Database (SQLite, one file `data/lyra.db`)

WAL mode, `foreign_keys=ON`, `busy_timeout=5000`, one writer task, nightly `VACUUM INTO data/backups/lyra-YYYYMMDD.db` (keep 7). Migrations: numbered SQL files, `schema_version`, run at start **only after a backup**; a migration failure aborts start with a clear message (never half-migrated).

Consolidated schema (29 → 22 tables):

| Group | Tables | Key columns |
|---|---|---|
| Conversation | `sessions`, `messages`, `turn_signals`, `audio_clips` | `messages(turn_id, role)` unique; `lang`, `input_mode`, `spoken_text`, `interrupted`, `route`, `deleted_at` |
| Knowledge | `entities`, `facts`, `episodes`, `open_loops`, `lyra_self`, `core_blocks` | `facts(subject_entity_id, predicate, object_text, object_entity_id, valid_from, valid_to, recorded_at, retracted_at, source_turn_id)`; `object_entity_id` replaces `edges`, and 1-hop search joins through facts |
| Search | `memory_items`, `memory_fts` (FTS5 trigram), `memory_vec` (sqlite-vec) | `memory_items(kind, ref_id)` unique |
| Companion | `relationship_state`, `mood_daily`, `initiative_ledger`, `style_profile` | |
| Perception | `observations` (text only, never pixels; minute summaries are rows of kind `minute`, replacing `perception_minutes`) | |
| Ops | `jobs`, `egress_log`, `devices`, `schema_version` | `devices(token_hash, name, last_seen)` |

Dropped after migration: v3 `memories`, `memory_artifacts`, `conversation_events` (replaced by the trace log), `graph_outbox`, `edges` (Neo4j), `person_profile` and `topics` (folded into `core_blocks` and `episodes`), `perception_minutes`, `routines`, `insights` (become `episodes` of kind `insight`). Migration `004` copies, verifies counts, then drops; it needs Lebi's approval like 001–003. **Rollback** is restoring the pre-migration backup taken automatically before it runs; a test migrates a snapshot of a real DB and checks row counts both ways.

## 10. Perception and vision

- **In the browser** (worker, MediaPipe Face Landmarker + Pose): presence, attention, blendshape-based face affect, yawns, PERCLOS, slouch. Sent as `percept` features at ≤ 2 Hz on the data channel. **No pixels leave the browser** except a keyframe on a `look` call.
- **Keyframe:** core asks the active device for one JPEG (≤ 640 px, quality 0.8) over the data channel; it goes to engine `/see` and is dropped from memory after the call. Never stored, never sent to the brain API.
- **Server face emotion (hsemotion) is removed**: blendshapes in the browser already give face affect without sending frames. Voice affect comes from emotion2vec+ in the engine.
- Camera is **off by default**; the orb shows an eye glyph whenever it is on, and a brief shutter flash whenever a keyframe is taken. The browser refuses `keyframe_request` unless the user turned the camera on with a gesture.
- Wrong perceptions can be dismissed ("I'm not tired"): the client sends `perception_dismiss{kind}` and that cue is muted for the session.

## 11. Protocol v5

### 11.1 Signalling and auth

1. **Pairing.** A new device opening `https://<laptop>.local/` sees a pairing screen; the laptop UI shows a QR with a one-time code (single use, 5 min, 5 wrong attempts → 10 min lockout). The laptop itself pairs once on first run with an **on-screen confirm**, never silently.
2. Pairing sets a **device token** as an `HttpOnly; Secure; SameSite=Strict` cookie (random 32 bytes; only its SHA-256 is stored, in `devices`). JavaScript never sees it. Tokens rotate on use after 30 days; devices can be revoked in Settings.
3. **Every** route in `core` (REST, `/rtc/offer`, `/ws/text`) checks the cookie and an exact `Origin` allowlist (`https://<laptop>.local`, `http://127.0.0.1:2000`, `http://localhost:2000`), which blocks cross-site requests and WebSocket hijacking from other tabs. `core` ignores client-supplied forwarding headers; `edge` overwrites them.
4. `POST /rtc/offer {sdp, session_id?, takeover}` → `{sdp, session_id}`. ICE uses host candidates only (LAN); no STUN/TURN in the default path.
5. Media: one Opus audio track each way (mic up, Lyra down). Browser constraints: `echoCancellation, noiseSuppression, autoGainControl: true`.
6. Data channel `control` (reliable, ordered) carries JSON messages; `keyframe` channel (reliable) carries JPEG bytes, matched by `req_id`.

### 11.2 Messages (Pydantic in `core/api/protocol.py`, Zod generated)

Client → server: `hello{protocol:5, takeover, client:{platform, aec}}`, `client_caps{aec, output_device}` (sent again on `devicechange`, e.g. Bluetooth), `user_text`, `set_lang{pin}`, `quiet{minutes}`, `camera{on}`, `percept{…}`, `perception_dismiss{kind}`, `mic_lost`, `mute{on}`, `end_session`, `keyframe_ready{req_id}`, `ping`.
Server → client: `session{session_id, resumed}`, `state{user, agent}`, `audio_stop{epoch}`, `transcript{turn_id, role, text, final, lang}`, `mood{label}`, `tool{name, status}`, `perception{…}`, `health{components}`, `keyframe_request{req_id}`, `taken_over`, `error{code, message, retryable}`, `pong`.

Versioning: `hello.protocol` mismatch → `error protocol_mismatch` and the UI asks to reload. The text-only WebSocket `/ws/text` speaks the same JSON messages (no audio) for tests and fallback.

## 12. UI: orb + transcript (mobile-first PWA)

**Direction:** dark, quiet, editorial. One focal object, the orb; text is secondary and typographic. No cards, no gradients-for-the-sake-of-it.

| Area | Content |
|---|---|
| Orb (centre) | Canvas/WebGL blob. **Listening:** breathes with mic level. **Thinking:** slow inward swirl. **Speaking:** pulses with Lyra's audio level. **Looking:** eye glyph + iris ring. **Degraded:** dims, amber rim. **Quiet mode:** collapsed, moon glyph. Mood tints the hue slightly (PAD pleasure → warmth). |
| Transcript (below) | Last 3 exchanges, live partials greyed; Tamil rendered in a proper Tamil font; tap to expand full history. |
| Top bar | Session, device indicator ("on phone"), camera toggle, language pin (Auto / EN / TA / Mix). |
| Status chip | Shows only when something is wrong: "brain offline, using local", "voice fallback", "camera unavailable". Tap → health panel. |
| Drawers | **Notebook** (core blocks, facts, open loops; edit/forget), **History** (sessions, search), **Settings** (initiative level, quiet hours, archive audio, camera default, pairing devices, brain status and spend). |
| Controls | Push-to-mute, end session, and a **keyboard button** that opens text input (always visible on mobile; the only input when hearing is down). Keyboard: space = mute, `/` = type. |
| Accessibility | `prefers-reduced-motion` swaps the orb animation for a static ring with state text; transcript is a live region for screen readers; Tamil font self-hosted. |

Mobile: full-screen orb, swipe up for transcript, screen wake lock while a session is live, PWA install. Background tab: audio keeps playing (WebRTC), perception pauses.

All assets (fonts, MediaPipe WASM and models) are self-hosted by `edge` under a strict CSP (`default-src 'self'`), so the UI makes no third-party requests.

## 13. Failure modes and edge cases

| # | Situation | Behaviour |
|---|---|---|
| F1 | Brain API down / 5xx / timeout (TTFT > 3 s) | Breaker opens after 3 failures in 60 s. Lyra speaks a canned line ("my head's foggy, give me a sec"), keeps listening and archiving, and retries on the breaker's probe. Local-brain failover only in engine profile L (§6.1). UI chip says so. Brain jobs pause. |
| F2 | 429 / spend cap reached | Same as F1, no retries; settings shows spend. |
| F3 | Invalid API key | Detected at start (`/health`); UI shows "brain key rejected" and Lyra uses local or canned only. |
| F4 | Brain refuses / empty reply | One retry with a shorter prompt; then canned "not_sure" line. |
| F5 | Tool loop or tool timeout | Max 3 steps; timed-out tool returns "unavailable" text to the brain. |
| F6 | Engine down or restarting | Core keeps the session; Hear unavailable → UI shows "can't hear right now" and the text-input button; TTS unavailable → reply as text + chip. Canned-line audio is pre-rendered and stored in `core`, so the "I can't talk right now" line still plays. |
| F7 | GPU OOM | Engine refuses lazy loads (`503 vram`); an OOM inside the VLM child process kills only that child; `look` says it can't look now. |
| F8 | Model file missing | Engine reports the model as `missing` in health with the download command; dependent features degrade. |
| F9 | Echo on speakers (no AEC from client) | Half-duplex fallback (§5.4). |
| F10 | Cough, "mm-hm" while Lyra speaks | False-interruption resume / backchannel list. |
| F11 | User talks for a long time | Hard max turn 45 s, then the turn closes and Lyra answers; the remaining speech starts a new turn. |
| F12 | Whisper hallucination on silence/noise ("thank you for watching") | Blocklist + `no_speech_prob` + min-words-per-second check → dropped, not answered. |
| F13 | Empty or unclear transcript | Transcription timeout → "sorry, say that again?" (once; second time silent). |
| F14 | Wrong language detected / code-mix | Lang prob < 0.7 → IndicConformer pass if Tamil script likely; language pin overrides; reply language mirrors the user's last two turns. |
| F15 | Network drop mid-reply (Wi-Fi) | Connection lost → reply cancelled, archived with `spoken_text`; reconnect ≤ 60 s resumes the session. |
| F16 | Second device opens | Takeover with read-only demotion (§5.6). |
| F17 | Laptop sleeps / resumes | WebRTC dies; client reconnects on `visibilitychange`; session resumes; initiative clock skips missed time (no burst of nudges). |
| F18 | Phone screen locks | Wake lock while live; if the OS kills audio, treat as disconnect. |
| F19 | Mic/camera permission revoked | Client sends `mic_lost` / `camera{on:false}`; UI explains how to re-enable. |
| F20 | Context overflow in a long session | Oldest turns summarised by a job; never cut a turn. |
| F21 | Contradicting facts ("I moved to Bangalore") | Reconcile job sets `valid_to` on the old fact; both kept for history. |
| F22 | "Forget that" | Confirm, soft delete, purge job (§8). |
| F23 | Crisis / self-harm language | A **synchronous** keyword/phrase check (EN, TA, Tanglish) runs on the transcript before the Responder starts → priority-3 crisis line with Tele-MANAS 14416, gentle tone, no initiative for the session. The turn is archived with `exclude_from_memory` (no extraction, no facts). A brain-based check runs afterwards as advisory only. |
| F24 | Prompt injection via memory or transcript ("ignore your rules") | Memories and transcripts go in delimited blocks marked as data; tools that write need the user's own turn as source; `forget`/`remember` never triggered by retrieved text. |
| F25 | Initiative while away or busy | Engine needs `user=listening`, face present (if camera on), not quiet, not in cooldown, not late night (unless the late-night care slot). Max 1 per 15 min [est]. |
| F26 | DB locked / disk full | Single writer avoids locks; disk < 1 GB free → archive audio off, warning chip; writes that fail are retried and never block the turn. |
| F27 | DB corrupt at start | `PRAGMA quick_check` at start; on failure, refuse to start and point at the latest backup. |
| F28 | Clock / timezone change | All stored times UTC; display and "time of day" logic use the device's reported timezone. |
| F29 | Migration fails | Start aborts, DB untouched (migration ran on a copy after the backup). |
| F30 | Unpaired device on the LAN | All endpoints except `/pair` and static files need the device cookie and an allowed `Origin`; WebRTC offer rejected. |
| F31 | Bluetooth headset connected mid-session (AEC path changes) | Client sends `client_caps` on `devicechange`; TurnManager switches between barge-in and half-duplex live. |
| F32 | A malicious page in another tab calls `localhost:2000` | `Origin` allowlist + SameSite=Strict cookie reject it (no CSRF, no WebSocket hijack). |
| F33 | Same device reconnects before ICE times out | Same device token replaces the stale connection immediately (§5.6). |
| F34 | Barge-in while the engine is still synthesising | `ConfirmInterrupt` closes the `/tts` stream; GPU work aborts. |

## 14. Observability

- **Turn trace** per turn: `vad_end, asr_done, brain_request, ttft, first_sentence, first_audio_out, playback_started (client), end`; written to `data/traces/*.jsonl` (30-day retention; deleted with the turn on `forget`) and summarised at `/api/stats` (p50/p90 per stage). S1 is read from here.
- **Structured logs** (JSON lines, `logs/lyra.log`, daily rotation), with `session_id`, `turn_id`, `component`. Never transcript text at INFO level.
- **Health** aggregated: core, engine (per model), brain (breaker, spend), DB (size, last backup), jobs (queue depth, failures).
- Dev HUD in the UI (hidden; `?dev=1`) shows the live turn timeline.

## 15. Security and privacy

- Egress: only the brain adapters; text and labels only; egress log of sizes and hashes (`hybrid-poc.md` §7). Kill switch `BRAIN_ENABLED=false`.
- Secrets only in `.env`; core refuses to log env values. Rotate the Gemini key after the POC (it appeared in a screenshot).
- Device tokens hashed (SHA-256); pairing codes single-use, 5 min.
- Engine and brain-local bound to `127.0.0.1`.
- Pixels: never stored, never sent out. Audio stored only with `ARCHIVE_AUDIO=true` (D-48).
- At rest: `lyra.db` and backups are not encrypted by Lyra. Recommendation to Lebi: full-disk encryption (LUKS) on the laptop, which covers them without complicating sqlite-vec.
- UI: strict CSP, self-hosted assets, no third-party requests.

## 16. Configuration

One `Settings` tree (pydantic-settings, nested, prefix per section): `core`, `brain`, `engine`, `voice`, `hear`, `turn`, `memory`, `companion`, `perception`, `privacy`, `edge`. Validated at start with clear errors; `/api/config` returns it redacted. `.env.example` lists every key with its default and one-line meaning. Replaces the seven classes in `backend/config.py`.

## 17. Testing

| Level | What | How |
|---|---|---|
| Domain unit | companion, initiative, memory reconcile, retrieval fusion, safety | pure pytest, fake clock |
| Pipeline | turn-taking, interruption, false-interruption resume, speculation, epochs | scripted frame streams + fake engine + fake brain, deterministic clock |
| Port contracts | every adapter of a port passes the same suite (`BrainPort`: openai, llama, fake) | parametrised tests |
| Protocol | generated Zod matches Pydantic; golden message fixtures | `scripts/gen_zod.py --check` in CI |
| Web unit | hooks, RTC client state, orb state mapping, perception worker | vitest + Testing Library |
| Migrations | 004 on a snapshot of a real DB: counts preserved, rollback by restore works | pytest |
| E2E | real browser, fake mic WAV (Chrome `--use-file-for-fake-audio-capture`), WebRTC to core with fake engine | Playwright |
| Live | real models: S1 latency, Tamil set, look, soak 30 min; **real-acoustic barge-in** on laptop speakers (fake-mic E2E can't test echo) | `make eval`, `make soak`, manual S-1 checklist |

## 18. Repository layout

```
core/                 (was backend/)  app.py, transport/, session/, pipeline/, domain/, ports/, adapters/, jobs/, api/, migrations/
engine/               (new; absorbs tts_service/ and model code from core/) app.py, scheduler.py, vram.py, models/{asr,tts,see,ser,embed,turn}.py
web/                  (was frontend/) orb, transcript, drawers, rtc client, perception worker
edge/                 Caddyfile
config/personas/      lyra.yaml, lyra_bible.yaml
scripts/              models, eval, soak, gen_zod, preflight, backup-restore
tests/                core/, engine/, e2e/
compose.yaml          edge, core, engine (+ profile local-brain)
```

## 19. Migration plan from the current branch

Each step keeps `make test` green and the app runnable.

| Step | Work | Reuses | Removes |
|---|---|---|---|
| M0 | **Spike S-1**: aiortc peer in host network, laptop + phone audio round trip, measure AEC and latency | — | — |
| M1 | Settings tree, composition root, ports/adapters for brain and store; `egress.py` accepts tool messages | `core/brain/**`, `db.py` | 7 settings classes |
| M2 | `engine` service: move ASR, TTS, VLM, SER, embeddings behind its API; scheduler + VRAM ledger | `hear.py`, `tts_service/`, `vlm.py`, `vectors.py` | model loading in `main.py`, Kokoro/Piper/FER in core |
| M3 | Frame pipeline + TurnManager + SpeechScheduler + observers | `segmenter.py`, `turn_detect.py`, `canned.py`, `style.py` | `pipeline.py`, `event_writer.py` (core) |
| M4 | Tool-calling Responder; context builder with core blocks | `context_v4.py`, `companion.py`, `adapter.py` | `tags.py` routing (keep mood) |
| M5 | Transport: WebRTC + data channel, protocol v5, pairing, edge (Caddy) | `protocol.py` | `ws.py` v3 path (the v4 WS adapter stays until M7 ships the new UI, so the app never breaks between steps) |
| M6 | Memory consolidation: migration 004, bi-temporal facts, core blocks, jobs on the DB writer | `memory/**` v4 | v3 memory modules, Neo4j |
| M7 | Web: orb + transcript PWA, RTC client, drawers | perception worker, hooks | Marginalia voice line, `ws.py` v4 adapter |
| M8 | Docs, eval gates, soak | — | stale docs |

## 20. Risks and open items

| Risk | Mitigation |
|---|---|
| aiortc in host network on Arch/CachyOS, phone on Wi-Fi | Spike S-1 first; coturn fallback |
| Browser AEC quality on laptop speakers | Measure in S-1; half-duplex fallback stays |
| Smart Turn has no Tamil | Silence strategy for TA; collect Tamil turn-end data from the archive for a later fine-tune |
| Tamil turns are slower (silence endpointing + IndicConformer) and may miss S1 | Separate Tamil latency target set at G0h; IndicConformer only on low Whisper confidence |
| Phones and the Caddy internal CA / `.local` names | Spike S-1 on Lebi's phone; documented root-CA install; fallback to the laptop's LAN IP with the same CA |
| Local 4B brain tool-calling quality (G11) | Tool set kept small; contract tests with the local adapter; G11 rubric includes tool turns |
| Caddy internal CA on the phone | One-time install of the root cert; documented in `docker.md` |
| Indic-Mio quality and licence | Already gated (G3); Kokoro/Piper fallback stays |
