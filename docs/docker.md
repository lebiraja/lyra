# Docker

Describes the system as it runs today. Target deployment: [`v4/system-design.md`](v4/system-design.md) v1.1 (not built).

## Prerequisites
- Docker + Compose v2
- NVIDIA driver + `nvidia-container-toolkit` (backend reserves the GPU for Whisper)
- ~5 GB disk for models
- `.env` with `BRAIN_API_KEY`, `BRAIN_MODEL_REPLY/THINK/UTIL` (brain is an API)

## Run (standalone v4 stack, project `lyra-v4`)
```bash
cp .env.example .env          # set BRAIN_* and HF_TOKEN (downloads only)
make models                   # one-time into ./models/ (kokoro, silero, piper-tamil)
docker compose -f docker-compose.v4.yml up -d --build
```
Open http://localhost:2000. Whisper, SER, FER, e5 and SmolVLM2 weights download on first use into `lyra_whisper-cache`. The Piper Tamil voice is `models/piper-tamil/ta_IN-Valluvar-medium.onnx` (from `Jeyaram-K/piper-tamil-voices`, ValluvarNeural-medium).

## Services (`docker-compose.v4.yml`)
| Service | Container | Host port | Notes |
|---|---|---|---|
| backend | lyra-backend | 127.0.0.1:2324 → 2323 | GPU; `env_file: .env`; forces `SEMANTIC_MEMORY_ENABLED=false`, `TTS_PROVIDER=local` |
| frontend | lyra-frontend | 2000 | nginx; proxies `/api`, `/ws` to `backend:2323`; waits for backend healthy |

No `llm`, `neo4j` or `tts` service in this file. Only the brain API call leaves the host.

Healthchecks: backend `GET /api/health` every 15 s (5 retries, 240 s start period for model load); frontend `wget` on `:2000` every 30 s.

## Volumes
| Mount | Purpose |
|---|---|
| `./models/{kokoro,silero,piper-tamil}` (ro) | TTS and VAD models |
| `lyra_whisper-cache` | Hugging Face cache (Whisper, SER, FER, embeddings, VLM) |
| `lyra_clarity-data` (pinned name, D-41) | `/app/data`: `lyra.db`, archive audio. Never create an empty replacement |
| `./logs` | `lyra.log`, daily rotation, 30 days |

`Dockerfile.backend` installs `libxcb1 libgl1 libglib2.0-0` (needed by the FER stack).

## Legacy `docker-compose.yml`
Older multi-service file, not the current run path. Profiles: `local-brain` (`llm`, llama.cpp on `127.0.0.1:2380`, for `BRAIN_PROVIDER=local` swap-back, G11), `voice` (`tts`, Indic-Mio on internal 8081, `TTS_PROVIDER=service`), `memory` (`neo4j`). `make up/down/logs/build/clean` target this file; the v4 stack uses `make up-v4 / down-v4 / logs-v4`.

## Commands
```bash
docker compose -f docker-compose.v4.yml logs -f backend
docker compose -f docker-compose.v4.yml down
make test          # backend pytest with source bind-mounted; fake engines, no GPU (474 passed)
make test-smoke    # real-model smoke tests (after make models)
make dev           # vite dev server :5173 against a running backend
```
Offline test run: `docker run --network none` with `backend`, `tests`, `scripts`, `config` mounted.

End-to-end voice checks (synthesized speech, no mic):
```bash
docker compose -f docker-compose.v4.yml exec -e PYTHONPATH=/app backend python tests/e2e_voice_client.py
```
`e2e_tamil_client.py` and `e2e_personas_client.py` speak the older v3 messages (`set_session`), which `ws.py` still accepts until design step M5.

## Troubleshooting
- **backend unhealthy at start**: model load takes minutes; check `docker logs lyra-backend`.
- **Brain errors / canned replies**: check `BRAIN_API_KEY`, `GET /api/health` (`brain.breaker`), `GET /api/brain/egress` (kill switch, spend cap).
- **GPU not found**: `nvidia-ctk runtime configure --runtime=docker && sudo systemctl restart docker`.
- **Piper Tamil missing**: Tamil falls back to Kokoro; check `models/piper-tamil/`.
