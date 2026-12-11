# VERSIONS

SemVer per part. Bump every part you change. Unreleased changes are logged under **Unreleased** until a release is cut.

| Part | Current | Source of truth |
|---|---|---|
| backend | 4.0.0-poc.3 | `backend/main.py` (`FastAPI(version=...)`) |
| frontend | 3.0.0-poc.1 | `frontend/package.json` |
| WS protocol | 4 | `docs/API.md`, `frontend/src/types/protocol.ts` |
| persona (medusa → lyra in P0) | 1.1.0 | `config/personas/medusa.yaml` (human-touch prompt, July 2026) |
| docs | 2.5.0 | this file |

## Unreleased

### docs 2.4.0 → 2.5.0 (2026-12-11)
- `PROGRESS.md` generated from GitHub milestones (`make progress`); checklist, blockers and handover link to the issues.

### backend 4.0.0-poc.2 → 4.0.0-poc.3 (2026-12-07)
- Fix: async TTS `turn_id` NameError. Removed unused v3 hybrid retriever/assembler and `MEMORY_HYBRID_RETRIEVAL`, `MEMORY_RECENT_MESSAGE_LIMIT`, `MEMORY_SEMANTIC_LIMIT`.

### docs 2.3.0 → 2.4.0 (2026-12-07)
- Removed old and superseded plans (kept at tag `archive/pre-cleanup-2026-12-07`).

### docs 2.2.0 → 2.3.0 (2026-12-07)
- `CONTRIBUTING.md`, GitHub templates; CLAUDE.md, README, HANDOVER, BLOCKERS, architecture/API/docker docs synced to the running POC.

### backend 4.0.0-poc.1 → 4.0.0-poc.2 (2026-12-07)
- `EMBEDDING_MODEL` default e5-small (384-d); `BRAIN_UTIL_TIMEOUT_S` in `.env.example`; model script fixes; `make up-v4` targets. No behaviour change in the voice path.

### docs 2.1.0 → 2.2.0 (2026-12-07)
- System design v1.1 after five external reviews (`docs/v4/reviews/`), D-67, diagram regenerated.

### docs 2.0.0 → 2.1.0 (2026-12-07)
- New `docs/v4/system-design.md` and `docs/research/2026-12-architecture-patterns.md`; D-58…D-66.

### v4 hybrid POC (one PR, 2026-12-05)
- **backend 3.0.1 → 4.0.0-poc.1:** `BrainClient` API brain (Gemini via OpenAI-compatible endpoint) with egress log/kill switch/spend cap; tagged-frame protocol v4; Lyra rename with `medusa` alias and `lyra.db` copy-on-start; archive memory (migrations 001–003) and jobs; local glance (SmolVLM2); companion state (mood, style, relationship, initiative); V4 context assembler (`<now>` last, cache-stable prefix); Indic-Mio TTS service client with Kokoro/Piper fallback; eval kit and soak driver.
- **frontend 2.0.0 → 3.0.0-poc.1:** Marginalia UI, perception worker (MediaPipe in browser), generated Zod protocol, vitest.
- **WS protocol 3 → 4:** `hello`/takeover, tagged binary frames (0x01 mic, 0x02 TTS, 0x03 keyframe), close codes 4400/4409. Source of truth `backend/api/protocol.py`.
- **persona 1.1.0 → 2.0.0:** `lyra.yaml` (+ bible), `medusa` kept as alias.
- **docs 1.5.0 → 2.0.0:** architecture, API, docker and index synced to the POC.

### docs 1.4.1 → 1.5.0 (2026-12-04)
- Hybrid POC (D-49…D-53): new `docs/v4/hybrid-poc.md`; plan, checklist, DECISIONS, BLOCKERS (B-6, B-7), HANDOVER, user-model, CLAUDE.md, README and the docs index updated.

### docs 1.4.0 → 1.4.1 (2026-11-24)
- Added Apache 2.0 `LICENSE` and README License section.

### docs 1.3.0 → 1.4.0 (2026-11-24)
- Lyra rename in all docs (D-41). New: `docs/v4/user-model.md`, `docs/v4/persona.md`, `docs/v4/rename-lyra.md`, `docs/research/2026-11-human-likeness.md`, `docs/research/2026-11-user-modelling-memory.md`. Updated plan.md, checklist.md, DECISIONS (D-41…D-48), BLOCKERS, HANDOVER, CLAUDE.md, README and docs index.

### docs 1.2.0 → 1.3.0 (2026-11-11)
- Added `docs/v4/plan.md` (master plan) and `docs/v4/checklist.md`. Appended D-11…D-40 to DECISIONS. Updated BLOCKERS. Marked the v4 architecture and roadmap docs as superseded for decisions.

### backend 3.0.0 → 3.0.1 (2026-11-10) — cleanup, no behaviour change
- `print()` → `logger` in the pipeline failure paths and startup (`backend/main.py`, `backend/core/pipeline.py`), so they reach `medusa.log`.
- Removed the unused `app.state.db` alias and unused imports. Fixed stale "Friend persona" comments.
- Tests: the fake persona is renamed `clarity` → `plain`; unused imports and variables removed; new `tests/test_scripts.py`.
- Tooling: `make lint` (ruff pyflakes + `tsc`); `make test` bind-mounts the source, so no rebuild is needed after edits; `[tool.ruff]` in `pyproject.toml`.
- `.env.example`: Medusa header, `DB_PATH=/app/data/medusa.db` (it said `clarity.db`, which didn't match the code default), the emotion settings and `LOGS_DIR`.
- Fix: `make models` no longer runs host Python (see `docs/FIXES.md`).

### docs 1.1.0 → 1.2.0 (2026-11-10)
- Added `docs/research/2026-11-reference-repos.md` and `reference/README.md` (18 cloned repos, gitignored).
- Folded the findings into v4: new D-1 options (Gemma 4 E4B native audio, Indic-Mio 0.6B), Smart Turn has no Tamil, AEC reference, GLaDOS-style initiative engine.
- Archived the old plans to `docs/archive/`. Rewrote `README.md` for Medusa. Synced `API.md` (events, memory artifacts, `video_frame`, `emotion`), `docker.md` and v3 `architecture.md` (emotion and memory sections).

### docs 1.0.0 → 1.1.0 (2026-11-10)
- Added the v4 research and design set: `docs/research/*`, `docs/v4/*`.
- Added the default project docs: `STATUS.md`, `HANDOVER.md`, `DECISIONS.md`, `BLOCKERS.md`, `VERSIONS.md`, `docs/README.md`, `CLAUDE.md`.
- No code changes, so the backend, frontend, protocol and persona versions are unchanged.

## Planned
- **v4.0.0** (backend, frontend, protocol 4): perceptive companion, per `docs/v4/roadmap.md`. Protocol 4 is a breaking change (typed binary frames, percept messages).
