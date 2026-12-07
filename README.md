# Lyra

A voice companion that lives on your laptop. Talk out loud in **English, Tamil or Tanglish** and **Lyra** answers in her own voice. She notices your mood from your voice (and your face, if you turn the camera on), can glance through the camera when you ask, remembers everything you tell her, and over time behaves like a friend: she mirrors your language and energy, follows up on things you mentioned, and sometimes speaks first.

**Status: v4 hybrid proof of concept.** The brain LLM runs through an API (Gemini, OpenAI-compatible) so the pipeline could be built fast. Everything else is **local**: speech recognition, voice, emotion, vision, embeddings and storage. Only brain request text leaves the machine, under logged egress rules ([hybrid-poc.md](docs/v4/hybrid-poc.md)). The brain is swapped back to a local model at gate G11, after which nothing leaves the machine.

| Part | Today (POC) |
|---|---|
| Brain | Gemini via an OpenAI-compatible API (`BRAIN_*` in `.env`); local llama.cpp kept for the swap-back |
| Ears | faster-whisper large-v3-turbo (GPU int8), language detection; IndicConformer for low-confidence Tamil |
| Voice | Kokoro-82M (English) and Piper Valluvar (Tamil) on CPU; Indic-Mio service optional (`TTS_PROVIDER=service`) |
| Eyes | MediaPipe in the browser (features only, no pixels sent); SmolVLM2 locally for "what do you see?" |
| Emotion | voice (wav2vec2) and face (blendshapes / EmotiEffNet), CPU |
| Memory | SQLite archive of every turn, facts, open loops and a profile; hybrid FTS5 + vector search (multilingual-e5-small) |
| Companion | mood, style mirroring, relationship level, initiative (follow-ups, late-night care) |

## Quick start

Needs Docker with Compose v2, an NVIDIA GPU (6 GB is enough) and `nvidia-container-toolkit`.

```bash
cp .env.example .env     # set BRAIN_API_KEY, BRAIN_BASE_URL, BRAIN_MODEL_REPLY/THINK/UTIL
make models              # one-time: Kokoro, Piper Tamil, Silero (Whisper and others fetch on first start)
make up-v4               # backend + frontend
# open http://localhost:2000
```

| Command | What |
|---|---|
| `make test` | unit + protocol tests in Docker (fakes; no GPU, models or network) |
| `make test-smoke` | tests against the real ONNX models |
| `make lint` | ruff on backend/tests, `tsc --noEmit` on the frontend |
| `make logs-v4` / `make down-v4` | follow logs / stop |
| `make preflight` | check the GPU is free before starting |
| `make dev` | Vite dev server against a running backend |

Use headphones for now: on laptop speakers Lyra would hear herself, so interrupting her is off until WebRTC echo cancellation lands.

## Where it's going

The next structure is designed and reviewed: [docs/v4/system-design.md](docs/v4/system-design.md) (diagram below). WebRTC audio with echo cancellation, a small frame pipeline, separate `edge` / `core` / `engine` processes, a tool-calling brain, SQLite-only memory, and an orb-and-transcript app you can also use from your phone on the home network.

![Lyra v4 system architecture](docs/v4/diagrams/system-architecture.png)

## Docs

Start at **[docs/README.md](docs/README.md)** (index) and [HANDOVER.md](HANDOVER.md). How we work: [CONTRIBUTING.md](CONTRIBUTING.md). The running system: [architecture](docs/architecture.md), [API](docs/API.md), [docker](docs/docker.md), [fixes](docs/FIXES.md).

## License

[Apache License 2.0](LICENSE). Model weights downloaded by `make models` and on first start keep their own licences.
