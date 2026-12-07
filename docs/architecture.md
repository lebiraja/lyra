# Architecture

Describes the system as it runs today on `feat/lyra-v4-hybrid` (v4 hybrid POC). The target design (WebRTC, edge/core/engine split) is in [`v4/system-design.md`](v4/system-design.md) v1.1 and is not built.

## 1. Overview

Lyra is a bilingual (English + Tamil) voice companion for a single user. The browser streams mic PCM (and optionally camera percepts/keyframes) over one WebSocket; the backend detects turns, transcribes, builds context from memory and live perception, streams a reply from an API brain, and speaks it back sentence by sentence in the detected language. Only the brain (reply/think/util LLM calls) touches the network; ASR, TTS, VAD, emotion, vision, embeddings and storage are local. Actors: the user (browser), the backend, the brain API (Gemini via OpenAI-compatible endpoint).

## 2. Tech Stack

- Python 3.12, FastAPI, uvicorn, Pydantic v2, aiosqlite
- SQLite (`data/lyra.db`) + FTS + `sqlite-vec` 0.1.9 for vectors; no Redis/cache service
- STT: faster-whisper `large-v3-turbo` (GPU, int8); optional IndicConformer (`HEAR_MODE`)
- TTS: Kokoro-82M (EN, CPU), Piper `ta_IN-Valluvar-medium` (TA, CPU); optional Indic-Mio service via `HybridTTS` (`TTS_PROVIDER=service`)
- VAD / turn: Silero v5 (onnxruntime), smart turn detector (`TURN_DETECTOR=smart`)
- Emotion: SER wav2vec2 (CPU), FER hsemotion-onnx (CPU); vision glance: SmolVLM2 (lazy)
- Embeddings: `intfloat/multilingual-e5-small` (dim 384) via sentence-transformers 3.3.1 (D-57)
- Brain: `BrainClient`, provider `openai_compat` (Gemini endpoint); `local_llama` provider kept for swap-back (G11)
- Frontend: React + Vite + TypeScript, Zod (generated from `protocol.py` by `scripts/gen_zod.py`), nginx
- Infra: Docker Compose (`docker-compose.v4.yml`), NVIDIA GPU for Whisper

## 3. Services & Responsibilities

- `backend` (container `lyra-backend`): everything server-side, one process; GPU for Whisper
- `frontend` (container `lyra-frontend`): nginx serving the SPA, proxies `/api` and `/ws` to `backend:2323`
- `backend/api/ws.py`: `/ws/chat`, one `ConversationPipeline` + `Companion` per connection
- `backend/api/protocol.py`: v4 protocol source of truth (messages, binary frame helpers)
- `backend/api/rest.py`, `memory_rest.py`: REST (health, brain egress, sessions, memory/archive)
- `backend/core/pipeline.py`: turn state machine, STT, brain stream, segmenter, TTS
- `backend/core/brain/`: `BrainClient`, providers, egress log, control tags, spend cap, breaker
- `backend/core/companion.py`: percept, scene note, PAD mood (`mood.py`), style, relationship, initiative loop (30 s)
- `backend/core/context_v4.py`: `V4ContextAssembler`
- `backend/core/hear.py`, `stt.py`, `tts*.py`, `vad.py`, `turn_detect.py`: perception in/out
- `backend/core/emotion.py`, `vlm.py`, `glance.py`: SER/FER fusion, scene glance
- `backend/memory/services.py`: `MemoryServices` (archive writer, worker/jobs, hybrid search, knowledge, admin)
- `backend/db.py` + `backend/migrations/001–003`: SQLite store and schema
- Legacy compose services (`docker-compose.yml`): `llm` (profile `local-brain`), `tts` (profile `voice`), `neo4j` (profile `memory`); not used by the v4 stack

## 4. Full Application Flow

```text
Browser (mic, camera, UI)
  │ WS /ws/chat  hello → 0x01 mic PCM16, percept, 0x03 keyframe
  ↓
nginx :2000 ── /api,/ws ──→ backend :2323
  ↓
Silero VAD + turn detector ── end of turn
  ↓
Whisper STT (GPU) ∥ SER ──→ lang (p<0.7 → en)
  ↓
V4ContextAssembler
  system + frozen profile + history
  + <now> (percept, scene, mood, memory hits)
  ↓                                ↑ hybrid search
BrainClient ──HTTPS──→ Gemini      │ (FTS + e5 vectors)
  │ token deltas   (egress log,    SQLite (lyra.db)
  │  breaker, cap, kill switch)
  ↓
ControlTagParser  [think]/[look]/[mood:x]
  ↓
SentenceSegmenter → clean_for_speech()
  ↓
TTS: en Kokoro │ ta Piper (or Indic-Mio)
  ↓
WS: assistant_delta/done + 0x02 TTS PCM16
  ↓
Browser playback ── playback acks ──→ backend
  ↓ (after turn)
archive writer → worker jobs (brain util) → facts/episodes/profile
```

States: `listening → transcribing → generating → speaking`. Echo guard: mic ignored while busy plus `ECHO_TAIL_S` unless `ALLOW_BARGE_IN=true` (cancels brain/TTS, sends `interrupted`). STT/TTS run in thread executors.

## 5. Backend Architecture

```text
┌───────────────────────── backend/main.py ──────────────────────────┐
│ lifespan builds all, hangs on app.state; routers: rest, memory_rest,│
│ ws                                                                  │
└──────┬───────────────────┬──────────────────────┬──────────────────┘
       ↓                   ↓                      ↓
  api/ws.py          api/rest.py           api/memory_rest.py
  (protocol.py)      health, brain,        facts, episodes, export,
       │             sessions              forget, archive
       ↓                   │                      │
┌─────────────┐            │                      │
│ Companion   │            │                      │
│ Pipeline    │            │                      ↓
│ V4Context   │            │            ┌──────────────────┐
└──┬───┬───┬──┘            │            │ MemoryServices   │
   │   │   │               │            │ archive, jobs,   │
   │   │   └───────────────┼──────────→ │ search, knowledge│
   │   ↓                   ↓            │ admin, profile   │
   │  engines          Database         └────────┬─────────┘
   │  STT TTS VAD      (db.py) ←─────────────────┘
   │  SER FER VLM          ↓
   ↓                  SQLite + sqlite-vec
 BrainClient → egress log, CircuitBreaker, spend cap → Gemini API
```

## 6. Data Models

SQLite `data/lyra.db` (copied from legacy `medusa.db` on first start, D-41); migrations `001_baseline`, `002_memory_v4`, `003_archive_user_model`.

- `sessions` (persona, title) 1—N `messages`, `conversation_events`
- Archive: turns (text, lang, optional audio path) with FTS + vector index; correctable/deletable
- Knowledge: `facts` (status active/superseded/deleted, confidence), `entities` (aliases), `episodes`, `routines`, `insights`, style, versioned profile (frozen into the system prompt)
- `memory_artifacts`, `memories` (legacy per-session summaries)
- Brain egress log (sizes and hashes only, never bodies; daily spend)
- Persona: `config/personas/lyra.yaml` (+ `lyra_bible.yaml`), single persona, locked per session

## 7. External Integrations

- Brain API: Gemini OpenAI-compatible endpoint (`BRAIN_BASE_URL`); models `BRAIN_MODEL_REPLY/THINK/UTIL`; `BRAIN_UTIL_TIMEOUT_S=25` for background JSON jobs; kill switch `BRAIN_ENABLED` (`PATCH /api/brain/egress`), `BRAIN_DAILY_USD_CAP`, circuit breaker, TTFT/stall timeouts. Disabled/open breaker degrades to canned lines.
- Hugging Face: one-time/lazy model downloads (Whisper, SER, FER, e5, SmolVLM2; Piper Tamil from `Jeyaram-K/piper-tamil-voices`)
- Optional Indic-Mio TTS container (`TTS_PROVIDER=service`, legacy compose profile `voice`)
- Optional Neo4j graph (`SEMANTIC_MEMORY_ENABLED`, off in v4 compose)
- `GLANCE_PROVIDER=brain` and `GLANCE_ALLOW_CLOUD_IMAGES` can send images to the brain; default `local_vlm` keeps them local

## 8. Environment & Config

Defined in `backend/config.py`, values from `.env` (see `.env.example`).

- Server: `HOST`, `PORT`, `DEBUG`, `DB_PATH`, `LOGS_DIR` (log `lyra.log`, daily rotation, 30 days), `HF_TOKEN`
- Brain: `BRAIN_PROVIDER`, `BRAIN_BASE_URL`, `BRAIN_API_KEY`, `BRAIN_MODEL_REPLY/THINK/UTIL`, `BRAIN_ENABLED`, `BRAIN_FALLBACK`, `BRAIN_DAILY_USD_CAP`, `BRAIN_TTFT_TIMEOUT_S`, `BRAIN_STALL_TIMEOUT_S`, `BRAIN_UTIL_TIMEOUT_S`, `BRAIN_PRICE_IN/OUT_PER_MTOK`, `LLM_*` (token/temperature/context)
- Speech: `STT_MODEL/DEVICE/COMPUTE_TYPE`, `HEAR_MODE`, `INDIC_CONFORMER_MODEL_DIR`, `TTS_PROVIDER`, `TTS_VOICE`, `TTS_SPEED`, `TTS_BASE_URL`, `TTS_LYRA_VOICE`, `TTS_FALLBACK`, `PIPER_TAMIL_ENABLED`
- Turn/audio: `VAD_*`, `TURN_DETECTOR`, `SMART_TURN_THRESHOLD_EN/TA`, `UTTERANCE_MAX_S`, `ALLOW_BARGE_IN`, `ECHO_TAIL_S`
- Memory: `MEMORY_ENABLED`, `MEMORY_*`, `ARCHIVE_AUDIO*`, `ARCHIVE_RETRIEVAL`, `MEMORY_JOBS_BRAIN`, `REFLECTION_*`, `OPEN_LOOP_MAX_FOLLOWUPS`, `EMBEDDING_MODEL`, `EMBEDDING_DIM`, `PROFILE_MAX_TOKENS`
- Emotion/vision: `EMOTION_*`, `GLANCE_*`, `VLM_MODEL`, `VLM_DEVICE`, `CAMERA_DEFAULT`
- Companion: `INITIATIVE_LEVEL`, `INITIATIVE_COOLDOWN_MIN`, `RELATIONSHIP_LEVEL_PIN`, `BACKCHANNEL_LEVEL`
- Legacy/off in v4: `LLM_BASE_URL`, `LLM_MODEL` (local-brain only), `SEMANTIC_MEMORY_ENABLED`, `NEO4J_*`
