# HANDOVER

Read this first. Newest entry on top.

---

## 2026-12-11 IST

**State:** no product code changed. The remaining work is in GitHub: 8 milestones (H1–H7 for the hybrid, then v4.0.0 for the local brain), epic #100, status in `PROGRESS.md` (`make progress`).

**Next step:** milestone H1. Ready now, no dependencies: #24 (CI), #25 (crisis line is not wired), #26, #31 (needs approval), #34. With Lebi: #23 (phone spike), #27 (first live pass).

### Rules that bite (new)
- **The repo is public.** No personal details, transcripts or eval data in issues, PRs or reports.
- **The GitHub issues win over `docs/v4/checklist.md`**, whose boxes were not ticked when PR #21 merged.

## 2026-12-07 IST

**State:** the v4 hybrid POC is **built and merged to `main`** (PR #21, D-54): API brain (Gemini) with egress log, kill switch, spend cap and breaker; protocol v4 websocket; Lyra rename; archive memory (migrations 001–003, approved by the merge); companion (mood, style, relationship, initiative); local glance; eval kit. Runs with `make up-v4` (backend + frontend only). 474 backend tests pass. A new structure is designed and externally reviewed: `docs/v4/system-design.md` v1.1 (D-58…D-67).

**Read first:** `CLAUDE.md` (technical map), `CONTRIBUTING.md` (how we work), `docs/v4/system-design.md` (target), `docs/v4/reviews/triage.md` (what the reviews changed).

**Next step:** M0, spike S-1: an `aiortc` peer with `edge` + `core` on host networking, audio round trip from the laptop and from Lebi's phone (after installing Caddy's root CA), measuring echo cancellation on laptop speakers and latency. Then M1 (settings tree, composition root, `egress.py` accepting tool messages).

### Rules that bite (new)
- **Cleanup 2026-12-07:** only `main` exists (local and remote); old branches, worktrees and docs are in the tag `archive/pre-cleanup-2026-12-07` and the bundle `~/Projects/archive/lyra-2026-12-07-cleanup/`. Older entries below may link to removed docs.
- **Run the POC with `docker-compose.v4.yml`** (`make up-v4`). `make up` still uses the old multi-service file.
- **`edge` and `core` will both use host networking** (D-58, D-67). Don't put `edge` back on the bridge network: it can't reach `core` on `127.0.0.1`.
- **No GPU local-brain failover in profile H.** It doesn't fit next to Whisper and the TTS (design §6.1).
- **Interruptions are pause → resume or confirm.** Only `ConfirmInterrupt` bumps the turn epoch.
- **Durable writes (archive, tool side effects, job enqueues) never go through the event bus.**
- **No tool side effects during a speculative reply.**
- **Piper Tamil comes from `Jeyaram-K/piper-tamil-voices`** (the old dataset URL returns 401). Embeddings are `multilingual-e5-small` (D-57).
- **No AI co-author trailers** in commits or PRs (Lebi is the only author).

## 2026-12-04 IST

**State:** docs only. Lebi chose a **hybrid POC** (D-49…D-53): the brain LLM runs through an **API**; ASR, voice, emotion, face, embeddings and storage stay **local**. After the pipeline is built and tested, the brain is swapped for a local model (gate **G11**) and the project finishes fully local.

**Read first:** `docs/v4/hybrid-poc.md` (wins over plan.md for the POC), then `docs/v4/checklist.md` phases P2H, P9H, PS.

**Next step:** unchanged for P0 (rename, hygiene fixes). Then **P2H** instead of P2: `BrainClient` + providers, local Whisper/IndicConformer hear stage, local VLM glance stage, egress log and kill switch. 👤 B-6 (provider + key) is needed before P2H.

### Rules that bite (new)
- **Only `BrainClient` may touch the network at runtime.** Text and labels only: never audio, pixels, keyframes, embeddings or the DB file. Egress log stores sizes and hashes, never bodies.
- **The API key lives in `.env` only** (`BRAIN_API_KEY`). Never in git, logs, docs or the egress log. Lebi owns the account.
- **The brain can't hear or see in the POC.** `HEAR_MODE=transcript_first`; `[look]` goes to the local VLM and passes text. Don't wire images or audio to the cloud (`GLANCE_ALLOW_CLOUD_IMAGES` stays false).
- **Keep `BrainClient`, `HearStage`, `GlanceStage` as interfaces.** The swap-back must be a config change plus gates, not a rewrite. Keep the prompt layout cache-stable (D-28).
- **S1 is relaxed only for the POC** (median ≤ 1.8 s [est]). v4.0.0 needs the original targets, so it ships after PS.
- **The `llm` service moves behind `--profile local-brain`** in P2H. v3 still runs it by default until then.

---

## 2026-11-24 IST

**State:** docs only. The product is now **Lyra** (D-41); the code still says `medusa`/`clarity` until the P0 rename PR. Plan revised with D-41…D-48: total-recall archive, five-layer user model, human-likeness, one voice, audio archive opt-in.

**Read in this order:** `docs/v4/plan.md` → `docs/v4/checklist.md` → `docs/v4/user-model.md` → `docs/v4/persona.md` → `docs/v4/rename-lyra.md`.

**Next step:** P0 task 0, the rename (`refactor/rename-lyra`), then the hygiene fixes.

### Rules that bite (new)
- **Never rename a compose volume key without pinning `name:`** to the existing volume. Otherwise compose creates an empty one and every conversation is orphaned.
- **The archive is the source of truth.** Facts, insights, the profile, vec/fts and Neo4j are projections. Never write user-visible knowledge that has no `source_turn_id`.
- **One voice (D-47).** Don't add a second TTS voice to any default path.

---

## 2026-11-10 22:36 IST

**State:** v3 (Medusa, single persona) runs: EN/TA voice loop, emotion (SER+FER), hybrid memory scaffolding. Tree clean on `main` at `75eace7`, plus the new docs from this session (uncommitted).

**This session:** research and docs, then a no-behaviour-change cleanup (backend 3.0.1) and a `make models` fix. 18 reference repos were cloned into `reference/` (gitignored). Lebi's goal for v4 is a companion that **sees** (camera: emotion, movement, activity), **hears**, **remembers** (graph memory) and replies **as fast as possible**, edge-only, natively EN + TA + Tanglish, with a fully new UI.

**Read in this order:**
0. **`docs/v4/plan.md` + `docs/v4/checklist.md`: the approved master plan (2026-11-11). Everything below is background.**
1. `docs/research/2026-11-current-state-audit.md`: what's broken or slow today
2. `docs/v4/architecture.md`: the proposed design (two-lane perception, one multimodal brain, single voice, idle-time memory)
3. `docs/v4/roadmap.md`: phases and benchmark gates G0–G7
4. `docs/v4/ui-redesign.md`: the "Marginalia" UI
5. `docs/research/2026-11-model-landscape.md` and `…-similar-projects.md`: evidence and sources
6. `docs/research/2026-11-reference-repos.md`: what reading 18 cloned repos in `reference/` changed. **GLaDOS is the closest blueprint.**

**Next step:** P0 in `docs/v4/checklist.md`. It contains two real bugs (Tamil-blind memory, duplicate summary injection) plus perf fixes. Use the issue → PR workflow. Bugs need a failing-first regression test.

### Rules that bite
- **6 GB VRAM is the hard limit.** A 4B multimodal brain, a 3B LLM-TTS and GPU Whisper together don't fit (architecture §4). Don't add a resident GPU model without a VRAM line item and a G0 measurement.
- **Host port 2323 is taken** (bedrock-proxy). The backend is published on `127.0.0.1:2324`.
- **Echo guard:** on laptop speakers the bot hears itself. Keep `ALLOW_BARGE_IN=false` unless AEC lands (architecture §3.4).
- **The protocol lives in three places:** `backend/api/ws.py`, `docs/API.md`, `frontend/src/types/protocol.ts`. Change all three together.
- **Model numbers in the docs are mostly unverified** (tagged [3p]/[vendor]/[est]). Don't quote them as facts. Run the gate.
- **Indic-Transcribe / Indic-Speak** are gated under the Indic Open Model License: fine for personal use, but don't bake the weights into public Docker Hub images (`lebiraja/clarity-*`).
- **Personal eval data** (voice, webcam stills) stays out of git.
- **Tests run in Docker:** `make test` (fake engines, no GPU needed, source bind-mounted). `make lint` runs ruff (pyflakes) and `tsc`.
- **`reference/` is third-party code:** read only, never run it, never copy without a licence check, never commit it (only its README is tracked).
- **Compose names `clarity-*` become `lyra-*` in the P0 rename**, with the data volume pinned by `name:` (see `docs/v4/rename-lyra.md`). Don't rename them any other way: renaming orphans the `clarity-data` volume on machines that have data.
- **A `.env` file must exist** for compose (`env_file: .env`). `cp .env.example .env`.
- **Run `make models` before any `docker compose run/up`.** Otherwise Docker creates the bind-mounted `models/kokoro`, `models/piper-tamil` and `logs/` as **root**, and the host-side download can't write into them. Fix: `docker run --rm -v "$PWD":/w alpine chown 1000:1000 /w/logs /w/models/*`.
