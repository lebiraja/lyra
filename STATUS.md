# STATUS

Activity log, newest first. One entry per feature, fix, refactor, config change, decision or blocker.

---

## 2026-12-11 — docs: remaining plan tracked in GitHub milestones

**Type:** docs / planning
**What:** Turned the design (M0–M8), the open gates and the full end-to-end testing into 77 issues (#23–#99) in 8 milestones, with epic #100. Added `scripts/progress.py` and `make progress` (writes `PROGRESS.md`).
**Found while checking the code:** the crisis line in `canned.py` is never played (#25); emotion2vec+ is not in the code (#44); `sherpa-onnx` is missing, so IndicConformer cannot run (#38); 7 gates have no runner (#34); `soak.py` defaults to a wrong WebSocket path (#35).
**Next:** milestone H1.

## 2026-12-07 — chore: repo cleanup

**Type:** chore / fix
**What:** Kept only what is needed.
- **Git:** only `main` remains, locally and on GitHub. Deleted 13 merged remote branches, 10 local branches and 7 agent worktrees (`~/Projects/lyra-wt`). The one unmerged commit (`feat/v4-memory`: knowledge-store and worker tests) was carried in. Backup: tag `archive/pre-cleanup-2026-12-07` + bundle and diffs in `~/Projects/archive/lyra-2026-12-07-cleanup/`.
- **Docs:** removed `docs/archive/` (4 v1–v3 plans) and the superseded `v4/architecture.md`, `roadmap.md`, `ui-redesign.md`, `rename-lyra.md`; index points to the tag.
- **Code:** removed the unused v3 `HybridMemoryRetriever` + `HybridContextAssembler` and their three settings (built at startup, never used since `V4ContextAssembler`). Fixed the async-TTS `turn_id` NameError (FIXES). `make test` now uses `docker-compose.v4.yml`. Ruff is clean.
- **Kept on purpose:** the v3 extractor/consolidator and Neo4j code (still wired, removal is design step M6 with migration 004, needs approval); `docker-compose.yml` (local-brain swap-back, Indic-Mio); `reference/` clones; both data volumes.
- **Tests:** 482 passed, 1 skipped.

## 2026-12-07 — docs: how we work, docs synced, v4 POC merged

**Type:** docs / config / milestone
**What:** Brought every top-level doc up to the current state and wrote down how we work.
- **New:** `CONTRIBUTING.md` (issue → PR flow, commits without AI trailers, code rules, tests, docs-sync table, approvals, AI agents, reference/ rules, releases), `.github/pull_request_template.md`, `.github/ISSUE_TEMPLATE/{bug,feature,config}`.
- **Rewritten:** `CLAUDE.md` (technical map of today's code + rules that bite), `README.md` (POC status, quick start, design diagram), `docs/architecture.md`, `docs/docker.md`, `docs/API.md` (current system, by the docs-keeper agent).
- **Updated:** `HANDOVER.md` (new entry), `BLOCKERS.md` (B-4 and B-6 closed, B-8 phone CA added), checklist ticks, docs index.
- **Config:** `make up-v4 / down-v4 / logs-v4`; `scripts/download_models.sh` fixes the Piper Tamil URL (401) and skips the GGUF unless `LOCAL_BRAIN=1`; `.env.example` gains `BRAIN_UTIL_TIMEOUT_S`; `EMBEDDING_MODEL` default is now e5-small (D-57).
- **Milestone:** PR #21 merged to `main` with Lebi's go-ahead, which also approves migrations 001–003.

**Next:** M0 spike S-1 (needs B-8).

## 2026-12-07 — docs: system design v1.1 after five external reviews

**Type:** decision / review
**What:** Five Antigravity workers (2 high, 3 medium) reviewed `docs/v4/system-design.md` with a minimal brief; outputs saved unedited in `docs/v4/reviews/r1…r5`. Claude verified their code claims (`egress.py:17`, `vad.py:10`, `jobs.py:31`, `search.py:133`, `docker-compose.v4.yml:48`) and triaged 37 findings (`docs/v4/reviews/triage.md`): 33 accepted, 1 partly, 1 risk, 2 rejected.
- **Design v1.1:** edge + core on host networking; engine VRAM profiles H/L; interruption split into pause/confirm; durable writes outside the event bus; cookie device auth, Origin allowlist, pairing lockout; no tool side effects while speculating; VAD/Smart Turn in core; SER wired; 24→48 kHz resampler; synchronous crisis check with `exclude_from_memory`; synchronous forget purge; priority DB writer; 22-table schema with `facts.object_entity_id` replacing `edges`; mobile text input, reduced motion, shutter indicator; M5 keeps the v4 WS until M7. Diagram regenerated.
- **Decision:** D-67.

**Next:** spike S-1 (also tests the phone CA install and real-speaker barge-in).

## 2026-12-07 — docs: v4 system design (architecture rework)

**Type:** decision / plan
**What:** Audited the merged v4 code (god-object pipeline, two memory systems, two protocols, unwired modules, no echo cancellation, ML inside the app process) and studied Pipecat, LiveKit Agents, Graphiti, Mem0 and Letta (new clones in `reference/`) plus the November corpus. Lebi chose: WebRTC audio, own frame pipeline, SQLite without Neo4j, laptop + phone on LAN, tool-calling brain, swap-back kept as a hard requirement, orb + transcript UI, graceful degradation.
- **New:** `docs/v4/system-design.md` (services, core layers, frames, turn-taking, engine/GPU scheduler, brain tools and prompt budget, memory tiers, 20-table schema, protocol v5, UI, 30 failure rows, tests, repo layout, migration M0–M8), `docs/research/2026-12-architecture-patterns.md`.
- **Decisions:** D-58…D-66.

**Next:** spike S-1 (aiortc in host network, laptop + phone, AEC and latency), then M1.
**Blockers:** migration 004 needs Lebi's approval when it lands.

## 2026-12-05 — feat: v4 hybrid POC integrated on one branch

**Type:** feature / refactor
**What:** All tracks merged into `feat/lyra-v4-hybrid` and wired: API brain + egress, protocol v4 websocket, Lyra rename, archive memory + jobs, local glance, companion (`<now>`, mood, style, relationship, initiative loop), V4 context assembler, TTS service client, eval kit. 474 backend tests pass (Docker, no network).
**Not done / open:** GPU/model gates (G0h…G11), 30-min soak, blind A/B, memory migrations 001–003 need Lebi's approval, embedder/sherpa deps not yet in the image, `TTS_PROVIDER=service` untested against real Indic-Mio.
**Next:** open the PR, Lebi approves migrations, run `make preflight` and G0h on the GPU box.

## 2026-12-04 — docs: hybrid POC (API brain, everything else local)

**Type:** decision / plan
**What:** Lebi asked for a hybrid approach: the brain LLM through an API for the POC and pipeline build, with ASR, voice, emotion and face fully local, then a swap to a local model once the pipeline is built and tested. Decisions D-49…D-53.
- **New spec:** `docs/v4/hybrid-poc.md` (data flow, Profile H, flow changes, POC targets, swap-back plan and gate G11, egress rules, config, failure rows E33–E36, risks).
- **Updated:** `plan.md` (POC notes, Profile H, gates G0h/G1h/G2h/G11, phases P2H/P9H/PS, risks, config), `checklist.md`, `DECISIONS.md`, `BLOCKERS.md` (B-6, B-7), `user-model.md`, `HANDOVER.md`, `CLAUDE.md`, `README.md`, docs index.
- **Honest cost:** his words, and over time archive text, go to the API provider during the POC; mitigated by the egress rules.

**Next:** P0 (rename + hygiene), then P2H.
**Blockers:** B-6 provider + key + spend cap; B-7 memory-job egress default.

## 2026-11-24 — chore: Apache 2.0 license

**Type:** config / legal
**What:** Added `LICENSE` (Apache License 2.0, verbatim from apache.org) and a License section in `README.md`. Downloaded model weights keep their own licenses.

## 2026-11-24 — docs: Lyra rename, total-recall archive, user model, human-likeness

**Type:** decision / plan / research
**What:** Lebi asked to store everything about him (all transcripts and conversations) fully locally, rename Medusa to Lyra, keep one voice, and make her more human and personal. Decisions D-41…D-48.
- **Research:** `docs/research/2026-11-human-likeness.md` (backchannels, voice presence, social penetration, the OpenAI/MIT dependence findings) and `…-user-modelling-memory.md` (Generative Agents, Zep/Graphiti, Mem0, O-Mem, PERMA).
- **New specs:** `docs/v4/user-model.md` (five-layer archive and user model, migration `003`, reflection, Notebook, archive API, edit/forget/export/rebuild), `docs/v4/persona.md` (Lyra bible, relationship levels, human behaviours, healthy-companion rules, gate G10) and `docs/v4/rename-lyra.md` (the code rename, done safely).
- **Updated:** `plan.md` (S9/S10, one-voice fallback, privacy, G10, phases, risks), `checklist.md`, the v4 docs renamed to Lyra, and the current-state docs naming.

**Next:** P0, starting with the rename PR, then the hygiene fixes.
**Blockers:** new 👤 decision: whether to turn on the audio archive (default off). Migration `003` approval joins B-4.

---

## 2026-11-11 — docs: v4 master plan + checklist (all decisions made)

**Type:** decision / plan
**What:** Lebi answered 12 product questions (D-11…D-22). I made and recorded the technical decisions (D-23…D-40).
- **Plan:** `docs/v4/plan.md` covers the model bill of materials (Gemma 4 E4B hears and sees, Indic-Mio voice, Smart Turn + Tamil, emotion2vec+, MediaPipe, EmbeddingGemma, SQLite + sqlite-vec + FTS5 + Neo4j projection), the full flow, the turn state machine, prompts, protocol v4, schema, a 28-row error matrix, tests, gates G0–G9 and phases P0–P9.
- **Checklist:** `docs/v4/checklist.md`.

**Next:** P0 hygiene fixes, then P1 eval kit (voice import from `~/Projects/voice-auth`).
**Blockers:** B-2 narrowed to ~15 min transcript correction + turn spot-check; see `BLOCKERS.md`.

---

## 2026-11-10 23:30 IST — chore: codebase cleanup + reference repos studied

**Type:** refactor (no behaviour change) + bug fix + research
**What:**
- **Cleanup:** unused imports (ruff pyflakes clean), `print` → `logger`, dead `app.state.db` alias, stale Clarity/Friend naming in tests, comments and docs, `.env.example` drift (`clarity.db` → `medusa.db`), and `make lint` / bind-mounted `make test`.
- **Docs:** old plans archived; README, API, docker and architecture synced with the code.
- **Bug fix:** `make models` crashed on a clean host because of a host-Python step. A regression test was added (`docs/FIXES.md`).
- **Research:** 18 repos shallow-cloned into gitignored `reference/` and read. **GLaDOS** (Gemma 4 E4B audio+vision, Autonomy Core) is the closest blueprint. HF speech-to-speech gives a reference **AEC** design. **Smart Turn has no Tamil.** **Indic-Mio 0.6B** is a VRAM-friendly Indic TTS. This changed D-1 (see D-8).

**Next:** Phase 0 bug fixes (Tamil-blind memory, duplicate summary injection, prompt order), then the eval kit.
**Blockers:** unchanged (`BLOCKERS.md`).

---

## 2026-11-10 22:36 IST — docs: v4 research and design set (no code changes)

**Type:** research / decision groundwork
**What:** Analysed the v3 codebase and UI, researched edge models (VLM, STT, TTS, turn-taking, SER, embeddings, memory) and similar open-source projects, and wrote the v4 "perceptive companion" proposal.
**Added:**
- `docs/research/2026-11-current-state-audit.md`: code and UI audit, 10 findings with `file:line`
- `docs/research/2026-11-model-landscape.md`: per-stage candidates with sources
- `docs/research/2026-11-similar-projects.md`: prior art (Open-LLM-VTuber, airi, Vocalis, openlive, Pipecat…)
- `docs/v4/architecture.md`, `docs/v4/ui-redesign.md`, `docs/v4/roadmap.md`
- Default project docs: `STATUS.md`, `HANDOVER.md`, `DECISIONS.md`, `BLOCKERS.md`, `VERSIONS.md`, `docs/README.md`, `CLAUDE.md`

**Key findings:**
- Memory retrieval and extraction are English-only: `[a-z0-9]+` tokeniser and English regexes, so Tamil memories score 0.
- Prompt layout defeats llama.cpp prefix caching.
- A 6 GB GPU can't host a 4B multimodal brain, a 3B LLM-TTS and GPU STT together. This is decision D-1.

**Next:** Phase 0 hygiene fixes (roadmap §2), then build the eval kit for gates G0/G2/G5.
**Blockers:** D-1 (VRAM profile) waits on G0–G3 measurements; see `BLOCKERS.md`.

---

## 2026-07-14 — Medusa single persona, human-touch prompt, rotating logs

Merged PR #7 (`feat/human-touch`). Details in `docs/FIXES.md`. *(Back-filled from git history.)*
