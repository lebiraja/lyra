# DECISIONS

Append-only. Records decisions, deviations and mistakes. Never rewrite an entry. Supersede it with a new one.

Format: `ID · date · status (proposed / accepted / superseded) · decision · why · alternatives`.

---

### D-0 · 2026-11-10 · accepted · v4 work starts with research and docs, no code
- **Why:** Lebi asked for a full research pass before building. The model landscape moved a lot in 2026 (Gemma 4, Qwen3.5, Indic-Transcribe, Indic-Speak, Smart Turn v3).
- **Alternatives:** prototype first (rejected: VRAM constraints make blind prototyping wasteful).

### D-1 · 2026-11-10 · proposed (open, see BLOCKERS) · VRAM profile for native Tamil voice
- **Options** (architecture §4):
  - **P2:** STT on the CPU, brain 4B and LLM-TTS on the GPU.
  - **P2-alt:** 2B brain, GPU STT, LLM-TTS.
  - **Aggressive quantisation.**
- **Why open:** depends on the measured G0–G3 numbers.
- **Current lean:** P2 if a CPU ASR passes G2 at ≤400 ms.

### D-2 · 2026-11-10 · proposed · single TTS voice for EN + TA
- **Lean:** Indic-Speak (or Svara) for everything, so the friend has one voice.
- **Risk:** Indian-accented English.
- **Decided by:** G3 blind A/B.
- **Fallback:** Kokoro for pure-EN chunks.

### D-3 · 2026-11-10 · proposed · licence posture for Indic Open Model License weights
- **Lean:** personal and local use only. Weights are downloaded by `make models`, never baked into public images.

### D-4 · 2026-11-10 · proposed · transport
- **Lean:** keep WebSocket, add typed binary frames and server-side AEC with a known reference.
- **Revisit:** WebRTC (Pipecat SmallWebRTC/aiortc) if AEC quality is poor.

### D-5 · 2026-11-10 · proposed · framework
- **Lean:** keep our pipeline (tested, small, echo guard proven) and borrow components (Smart Turn, transport ideas, eval patterns).
- **Alternative:** port to Pipecat (rejected for now because it would discard the tested pipeline and tests).

### D-6 · 2026-11-10 · proposed · perception split
- **Lean:**
  - Per-frame perception (MediaPipe face and pose) runs **in the browser**, sending feature JSON at ~4 Hz.
  - Scene understanding uses the **brain VLM on keyframes**, on triggers only.
  - Replaces the v3 5 Hz base64 JPEG stream.
- **Why:** zero server GPU cost per frame, privacy (no pixels leave by default), and one resident model.

### D-7 · 2026-11-10 · proposed · Neo4j off by default; SQLite + sqlite-vec for v4 memory
- **Why:** 15 GB RAM. JVM cost 1–2 GB. Single-user scale.
- **Neo4j stays** behind `SemanticGraphStore` and `--profile memory`.

### D-8 · 2026-11-10 · proposed · new D-1 options found by reading `reference/` (amends D-1, does not replace it)
- **P3:** Gemma 4 E4B as the brain that both **hears** (native audio and transcript) and **sees**. GLaDOS measured ~4.1 GB with vision. This removes Whisper from the GPU.
- **Indic-Mio 0.6B** as the Tamil/Tanglish/EN voice (~0.5 GB est.) instead of a 3B LLM-TTS.
- **Why:** together they may fit "sees + native Tamil voice" in ~5.2 GB without shrinking the brain.
- **Decided by:** G2 (E4B Tamil ASR) and G3 (Indic-Mio quality).
- **Evidence:** `docs/research/2026-11-reference-repos.md` §1, §5, §8.

### D-9 · 2026-11-10 · accepted · third-party repos live in a gitignored `reference/`
- **What:** read-only shallow clones for study. Only `reference/README.md` is tracked, and the folder is excluded from Docker build context.
- **Why:** Lebi asked to study prior art in-repo. Third-party code must not enter our history or images, and several repos have no licence file.

### D-10 · 2026-11-10 · accepted · old plan docs move to `docs/archive/`, not deleted
- **What:** `tamil_support_plan.md`, `emotion-aware-conversation.md`, `implementation_plan.md` and `human-like-memory-architecture-plan.md` are implemented or superseded. They were moved with `git mv` so history follows them.
- **Why:** keeps `docs/` focused on the running system and v4 without losing the reasoning.

---
## Master plan decisions (2026-11-11). Detail in `docs/v4/plan.md`

**From Lebi (asked 2026-11-10), all accepted:**
- **D-11 Voice:** one Indian female voice for EN, TA and Tanglish (a cloned timbre, so she has one identity).
- **D-12 Initiative:** balanced. She greets, follows up on remembered things and speaks up on strong cues, at most 1 unprompted line per 15 min, never while he talks. "Be quiet" mutes her.
- **D-13 Eyes:** camera only in v4.0. Screen awareness moves to v4.1.
- **D-14 UI:** the abstract "Marginalia" voice line, no avatar.
- **D-15 Distribution:** personal use only. Gated or Indic-licence weights are OK, but are never baked into public images.
- **D-16 Scope:** pure companion, no tools in v4.0.
- **D-17 Session:** open the app, press begin, then hands-free while the tab is open.
- **D-18 GPU:** Medusa owns the GPU. Budget ≤ 5.6 GB, hard cap 5.9 GB, and `make preflight` checks for foreign GPU processes.
- **D-19 Language:** mirror the user (EN/TA/mix), with a UI pin.
- **D-20 Memory:** keep everything, indefinitely, and make it editable: facts, episodes, routines, mood notes. Never pixels or audio. Unconfirmed facts decay out of retrieval.
- **D-21 Thinking:** spoken ack ≤ 0.8 s, answer ≤ 5 s, with a reasoning budget.
- **D-22 Eval data:** voice from `~/Projects/voice-auth` (41 clips, ~56 min, labelled en/ta/mixed, no transcripts). Images from open datasets (COCO, FER-2013, HMDB51).

**Technical, all accepted:**
- **D-23** Gemma 4 E4B (`ggml-org/gemma-4-E4B-it-GGUF` Q4_0 + mmproj Q8_0) is the single brain that hears (`input_audio`) and sees. Clips are capped at 28 s, and the turn is force-ended at the cap.
- **D-24** llama.cpp runs `--parallel 2`. Slot 0 is conversation only and slot 1 is utility. The `InferenceScheduler` uses priority classes and preemption.
- **D-25** Parallel hear: the slot-0 reply comes from audio while slot 1 transcribes. The transcript replaces the audio in history. `transcript_first` is the fallback mode, and G7 picks the default.
- **D-26** Self-routing: the brain's first tag `[think]` or `[look]` triggers at most one re-issue on the cached prefix. There is no separate classifier.
- **D-27** `[mood:x]` tags map to Indic-Mio emotions. Medusa keeps her own PAD mood state.
- **D-28** Cache-stable prompt: persona → profile (frozen per session) → history → `<now>` → user turn.
- **D-29** Perception has two lanes: MediaPipe in a browser worker sends 4 Hz percepts, and E4B glances run on keyframes with a motion-adaptive cadence. Camera alone never triggers speech.
- **D-30** The initiative engine follows the GLaDOS Autonomy design: slots, a uniform-JSON reviewer, deferral, a 15-min cooldown, back-off and a ledger.
- **D-31** Memory: SQLite is the source of truth, with sqlite-vec (EmbeddingGemma-300M) and FTS5 trigram, plus Neo4j as a rebuildable projection via an outbox. Retrieval uses RRF fusion and decay.
- **D-32** A numbered, forward-only SQL migration runner with a backup. The migration PR needs Lebi's approval.
- **D-33** Protocol v4: Pydantic is the source of truth, with generated Zod and a contract test. Binary frames are tagged (0x01/0x02/0x03). Version mismatch closes with 4400.
- **D-34** Single user: a new tab takes over (close 4409).
- **D-35** Half-duplex echo guard in v4.0. AEC (WebRTC APM, browser-stamped clocks) comes in P9, and barge-in is enabled only if G8 passes.
- **D-36** Per-session `TaskGroup`, plus a global scheduler, EventWriter and MemoryWorker. Blocking work runs in executors.
- **D-37** Observability: per-turn traces, per-component health, Prometheus metrics, and the dev HUD.
- **D-38** Only `llm` and `tts` use the GPU. `backend` becomes CPU-only `python:3.12-slim`. Start order is llm → tts (VRAM-aware bf16/int8/unavailable) → backend. Neo4j runs by default with a 1G heap.
- **D-39** Noto Serif Tamil and Noto Sans Tamil, shadcn/ui restyled, and MediaPipe in a Web Worker.
- **D-40** Deferred to v4.1: screen, tools/MCP, speaker verification (voice-auth ECAPA), wake word, desktop wrapper.

**Pre-decided fallbacks:**
- G1/G2 fail → Profile B (Qwen3.5-4B + Whisper turbo + IndicConformer CPU).
- G3 fail → Svara → Indic-Speak → Kokoro + Piper.
- G4 fail → Qwen3-Embedding-0.6B.
- G5 fail → own Smart Turn fine-tune.
- G6 fail → keep wav2vec2.
- G8 fail → half-duplex.

**Resolves:**
- D-1 → Profile A, pending G0 confirmation.
- D-2 → D-11.
- D-3 → D-15.
- D-4: WebSocket is kept, and AEC comes in P9.
- D-5: keep our pipeline.

---

## 2026-11-24 — Lyra rename, total recall, user model, human-likeness (D-41…D-48)

**Context:** Lebi: store everything about him (all transcripts and conversations) fully locally; rename Medusa to Lyra; just one voice; make her more human and personal, analysing him the way a friend would. Research: `docs/research/2026-11-human-likeness.md`, `docs/research/2026-11-user-modelling-memory.md`.

- **D-41 Name:** Lyra for product, persona and voice (formerly Medusa / Clarity). Docs renamed now; the code rename is P0 task 0 (`docs/v4/rename-lyra.md`). `medusa` stays as a persona alias; the DB is copied, not moved; the compose data volume is pinned by `name:`.
- **D-42 Total recall:** every turn is archived verbatim (user transcript, Lyra's full and actually-spoken reply, language, route, timestamps) with per-turn signals (voice emotion, speech rate, face affect, attention, SceneNote text). Kept forever, locally. The archive is the source of truth; facts, insights, the profile and all indexes are rebuildable projections (`make memory-rebuild`). Amends D-20.
- **D-43 User model:** five layers (archive → signals → knowledge → understanding → profile). A nightly reflection job (Generative Agents-style, importance-triggered) writes insights, routines, the style profile, topics, a mood timeline and open loops. No sensitive-category inferences. Migration `003` needs Lebi's approval (`docs/v4/user-model.md`).
- **D-44 Human behaviours:** mirrored length and energy, reactions instead of always answering, a light disfluency cap, an anti-repetition opener ring buffer, banned sycophantic openers, clarifying questions, callbacks and follow-ups. Backchannels are visual in v4.0 and spoken only after G8, opt-in (`docs/v4/persona.md`).
- **D-45 Consistent self:** persona bible + `lyra_self` memory. Drops v3's "Not an AI": honest about being an AI on his laptop, never invents a human body or past.
- **D-46 Relationship and wellbeing:** familiarity levels 0–4 gate teasing, nicknames and depth. Healthy-companion rules (pro-social, no guilt hooks, a late-night nudge, a social-time signal, a crisis path with Tele-MANAS 14416). New gate **G10** "feels like a friend".
- **D-47 One voice:** no second voice by default. On TTS failure, a pre-rendered line in Lyra's voice, then text mode (`TTS_FALLBACK=text`); Kokoro/Piper are only opt-in (`kokoro_piper`). Amends D-38 and the G3 fail path, which must keep a single voice.
- **D-48 Audio archive opt-in:** `ARCHIVE_AUDIO=false` by default; when on, user utterances are stored as Opus in `data/audio/` with retention. Pixels are never stored. Amends S8.

---

## 2026-12-04 — Hybrid POC: API brain, everything else local (D-49…D-53)

**Context:** Lebi: "full edge mode", but for the POC and to build the whole pipeline, use an API for the brain LLM only; ASR, voice, emotion and face stay fully local. After the pipeline is built and tested, swap the brain for a local model and finish. Spec: `docs/v4/hybrid-poc.md`.

- **D-49 Hybrid POC:** until gate G11, the brain runs through an API behind a `BrainClient` interface. This is a deliberate, temporary exception to "no cloud at runtime" (plan §1, §18, S8; user-model §1). The end state stays fully local. Amends D-23 (Gemma 4 E4B as the brain) for the POC only, and the "nothing leaves the machine" lines in D-42.
- **D-50 Hear and see move local:** the API brain takes text, not audio or pixels. Hearing is Whisper large-v3-turbo + IndicConformer (plan Profile B's hear stage, now the POC default) with `HEAR_MODE=transcript_first`. Scene/activity is a small local VLM (SmolVLM2, `GlanceStage`); `[look]` asks the VLM and passes **text** to the brain. Face, pose, emotion2vec+, Smart Turn, Silero, Indic-Mio and EmbeddingGemma are unchanged. Audio and pixels never leave the laptop (`GLANCE_PROVIDER=local_vlm`).
- **D-51 Egress rules:** one outbound path (`BrainClient`), text and labels only, an `egress_log` (sizes and hashes, not bodies), a kill switch (`BRAIN_ENABLED`), a separate switch for batch memory jobs (`MEMORY_JOBS_BRAIN`), a spend cap, and the provider's no-training terms recorded when the provider is chosen. These rules are code and tests.
- **D-52 Brain interface and swap-back:** `BrainClient`, `HearStage` and `GlanceStage` are interfaces with capability flags. The swap procedure (checklist phase PS) runs the dialog set, recall probes and the G10 rubric on both brains. **G11 (swap parity):** local brain ≥ 90% of the API baseline on the dialog rubric, S1 at the v4.0 target, VRAM ≤ 5.9 GB, G10 still passes. Candidates in order: Gemma 4 E4B (Profile A, also re-runs G1/G2) → Qwen3.5-4B text-only → Qwen3-4B-Instruct-2507 (v3's model). The API provider stays as an opt-in provider afterwards.
- **D-53 POC targets:** S1 relaxed to median ≤ 1.8 s, p90 ≤ 2.8 s [est, measured at G0h]. S2, S5, S6, S7 unchanged; S8 replaced by the egress rules. The v4.0 release (P9) still needs the original targets, so it comes after the swap.

**Consequences:** P2 splits into P2H (interfaces + local hear/see providers) and the E4B-specific work, which moves to the swap phase PS. G1 and G2 re-scope to G1h/G2h (local VLM and POC ASR); the original G1/G2 re-run in PS only if Profile A is tried. The `llm` service moves behind a `local-brain` compose profile. VRAM drops to ~3.6–4.4 GB [est]. New failure rows E33–E36. New blockers B-6 (provider and key) and B-7 (confirm the memory-job egress default).

**Honest cost:** Lebi's words, and over time the text of his archive, go to a third party. The reason is speed of building and testing the pipeline; the mitigation is §7 of the spec and a short POC window.

## D-54 — One PR for the whole v4 hybrid POC (2026-12-05)
Lebi asked for P0–P9 plus swap-back prep in a single PR instead of one per phase. Built by parallel tracks (brain, voice, UI, percept, friend, eval) merged into `feat/lyra-v4-hybrid`. **Deviation:** the per-phase "small, independently green PR" rule is waived; review is by track (see PR body). Hardware/human gates (G0h…G11, soak, blind A/B, 50-clip labelling) cannot be passed unattended and stay open in `docs/v4/checklist.md`.

## D-55 — `<now>` rides in the final user message (2026-12-05)
The volatile block is prefixed to the current user turn rather than sent as a second system message, so the system prompt and history stay byte-identical for prompt caching and hosted APIs that reject mid-conversation system messages still work. Fixes audit §3.2.

## D-56 — TTS provider is opt-in (2026-12-05)
`TTS_PROVIDER=local` (Kokoro/Piper) stays the default; `service` switches to the Indic-Mio container via `HybridTTS` with Kokoro/Piper fallback. Keeps the POC runnable before the voice model is downloaded and licence-checked.

## D-57 — Embedder: multilingual-e5-small for the POC (2026-12-05)
EmbeddingGemma needs sentence-transformers ≥ 5 and transformers ≥ 4.56 (gated), which would move the image off transformers 4.47 used by the SER model. POC uses `intfloat/multilingual-e5-small` (384-d, Tamil-capable) with sentence-transformers 3.3.1; `EMBEDDING_MODEL`/`EMBEDDING_DIM` are config. Revisit at the swap. Also: standalone `docker-compose.v4.yml` (backend + frontend only), Piper Tamil from `Jeyaram-K/piper-tamil-voices`, `BRAIN_UTIL_TIMEOUT_S=25` for background JSON jobs, embedder failures back off 5 min.

## D-58…D-66 — v4 system design (2026-12-07)
Lebi asked for a properly engineered architecture covering every feature, flow, UI, DB and service, with edge cases, after researching similar projects. Spec: `docs/v4/system-design.md`; research: `docs/research/2026-12-architecture-patterns.md`. Lebi chose each option below on 2026-12-07.
- **D-58 WebRTC for audio** (aiortc, peer-to-peer), control on a data channel, text-only WebSocket kept. **Deviation:** `core` runs with host networking so ICE advertises the LAN address; it reaches `engine` and `brain-local` on `127.0.0.1`. Validated by spike S-1 first; coturn is the fallback.
- **D-59 Own small frame pipeline** (Pipecat/LiveKit patterns: frame priority classes, turn epochs, speech handles, observers), no framework dependency.
- **D-60 Three processes:** `edge` (Caddy), `core` (no ML deps), `engine` (all local models, GPU scheduler, VRAM ledger). `brain-local` stays a profile.
- **D-61 SQLite + sqlite-vec + FTS5, single writer, Neo4j dropped**; bi-temporal facts; v3 memory tables migrated and removed by migration 004 (needs Lebi's approval).
- **D-62 Brain actions are tool calls** (`look`, `recall`, `remember`, `forget`, `set_reminder`, `think`); only `[mood:x]` stays a tag. Supersedes the tag routing of D-24/`tags.py`.
- **D-63 Design for the local brain** (8k context, ≤ 3 tool steps); G11 remains a hard requirement.
- **D-64 UI is an abstract orb + transcript**, mobile-first PWA. Supersedes the Marginalia voice line (`ui-redesign.md`).
- **D-65 LAN access with device pairing** (Caddy internal CA, QR one-time code, hashed device tokens).
- **D-66 Graceful, honest degradation**: canned lines in Lyra's voice, local-brain failover, a status chip naming the failed part.
- Also: server-side face emotion (hsemotion) is removed in favour of browser blendshapes (no frames leave the browser).

## D-67 — System design v1.1 after external review (2026-12-07)
Lebi asked for the architecture to be reviewed by Antigravity workers with a minimal brief (run `20261207-104146-283b`: 2× `gemini-4-hydrogen-high`, 3× `gemini-4-hydrogen-medium`). 37 findings; 33 accepted, 1 partly, 1 kept as a measured risk, 2 rejected (`docs/v4/reviews/triage.md`).
- **Mistake recorded:** v1.0 put `edge` on the bridge network while `core` was on host networking at `127.0.0.1`, so the proxy could never reach `core` (all five reviewers caught it). Both now use host networking.
- **Mistake recorded:** v1.0's interrupt bumped the turn epoch, which discarded the speech that false-interruption resume needed. Now `PauseSpeech` / `ResumeSpeech` / `ConfirmInterrupt`.
- **Mistake recorded:** v1.0 left `brain-local` outside the VRAM ledger and promised GPU failover that cannot fit next to ASR and TTS. Now engine profiles H and L; no GPU local failover in the POC (amends D-66).
- Also: durable archive writes bypass the best-effort event bus; device auth by HttpOnly cookie + Origin allowlist with no silent auto-pair (amends D-65); no tool side effects during speculative replies; VAD and Smart Turn run in `core` on CPU; `egress.py` must accept tool messages (M1).
