# Lyra v4: Hybrid POC (API brain, everything else local)

**Status:** APPROVED DIRECTION (2026-12-04), implementation not started · **Owner:** Lebi
**Decisions:** D-49 (hybrid POC), D-50 (hear and see move local), D-51 (egress rules), D-52 (brain interface and swap-back), D-53 (POC targets). Full text in `DECISIONS.md`.
**Extends [plan.md](plan.md).** Where this file differs from plan.md for the POC, **this file wins** until the swap gate (G11) passes. After the swap, plan.md Profile A or B is the end state again.

---

## 1. What changes, in one paragraph

Lebi wants to prove the whole pipeline end to end first, and swap the brain for a local model afterwards. So for the POC **only the brain LLM runs through an API**. Hearing (VAD, turn end, ASR, voice emotion), seeing (face, pose, scene), the voice (TTS), embeddings, memory storage and the UI all stay **local**. The brain no longer hears or sees: it gets text in and gives text out. Everything the brain used to do from raw audio or pixels is done by a local model that hands it text.

The end state is unchanged: a fully local Lyra. The POC just stops the 6 GB VRAM limit from blocking the pipeline work.

## 2. Where the data goes

```
 mic ─▶ VAD ─▶ Smart Turn ─▶ ASR (local) ─┐
 mic ─▶ emotion2vec+ (local) ─────────────┤   text + labels
 cam ─▶ MediaPipe (browser) ──────────────┤   only
 cam ─▶ keyframe ─▶ local VLM ─▶ SceneNote ┤
 memory (SQLite, vec, Neo4j, local) ──────┘
                    │
                    ▼   persona + profile + history + <now> + memory snippets
              ┌────────────┐     HTTPS, the ONLY outbound call
              │  BrainAPI  │ ─────────────────────────────▶ provider
              └────────────┘
                    │ text stream (+ control tags)
                    ▼
 ClauseSegmenter ─▶ TTS (local, Indic-Mio) ─▶ 0x02 frames ─▶ browser
```

**Never leaves the laptop:** raw audio, webcam pixels and keyframes, voice or face embeddings, the SQLite file, the full archive, the Neo4j graph, `data/audio/`.

**Does leave, in each brain request:** the persona prompt, the person profile (≤ 300 tokens), the windowed recent history as text, the `<now>` block (time, language, emotion labels, SceneNote text, the memory snippets retrieved for this turn), and the current user transcript. The extraction and reflection jobs (D-43) also call the brain, so over time the **text of the whole archive** passes through the provider in pieces.

This breaks the "no cloud at runtime" promise of v4.0 (S8, plan §18, user-model §1) for the duration of the POC. Rules in §7 limit the damage.

## 3. Component table (POC profile "H")

| Role | Component | Where | Status vs plan.md |
|---|---|---|---|
| **Brain (talk, think, route, extract, reflect)** | API behind `BrainClient` | **cloud** | **changed**: replaces Gemma 4 E4B |
| VAD | Silero v5 ONNX | local CPU | same |
| Turn end | Smart Turn v3.2 (EN) + smart-turn-tamil (TA/mix) | local CPU | same |
| **ASR** | faster-whisper `large-v3-turbo` int8 (EN + language ID) + `ai4bharat/indic-conformer-600m-multilingual` via sherpa-onnx (TA/mix) | local GPU / CPU | **promoted** from Profile B to the default; same routing rule (plan §4.2) |
| Voice emotion | `emotion2vec/emotion2vec_plus_base` | local CPU | same |
| Face and body | MediaPipe face + pose landmarkers in a Web Worker | browser | same |
| **Scene / activity (glance)** | local VLM on a keyframe, default `HuggingFaceTB/SmolVLM2-500M-Video-Instruct` (256M as the smaller option) | local GPU (shared) | **changed**: was the brain. Plan §4.1 already named SmolVLM2 as the fallback; it is now the default [est: model choice and size are decided at G1h] |
| **Voice** | Indic-Mio + MioCodec, one voice | local GPU | same |
| Embeddings | EmbeddingGemma-300M | local CPU | same |
| Memory | SQLite + sqlite-vec + FTS5 + Neo4j projection | local | same |
| Local brain (swap target and offline fallback) | `llm` service, behind compose profile `local-brain` | local GPU | **optional**: not started in the POC default |

### 3.1 VRAM and RAM in the POC (estimates, measured at G0h)

| Item | Est. |
|---|---|
| Whisper large-v3-turbo int8 + CTranslate2 context | ~1.3–1.5 GB |
| Indic-Mio LM + MioCodec (bf16) + PyTorch context | ~1.3–1.7 GB |
| Local VLM (SmolVLM2-500M, bf16) | ~1.0–1.2 GB |
| **Total** | **~3.6–4.4 GB** (limit 5.9 GB) |

The ~4.4 GB that Gemma 4 E4B needed is free, so the over-budget ladder (plan §3.1) is not needed for the POC. RAM drops by the llama.cpp host side (~2.5 GB). The headroom is deliberate: it lets the VLM and ASR be tried at larger sizes during the POC, and it is the room the swap-back (§6) has to win back.

## 4. How each flow changes

### 4.1 Voice turn (replaces plan §6.3 for the POC)

```
Silero ─▶ Smart Turn ─▶ utterance
   ├─(a) HearStage.transcribe(audio)   ─▶ transcript + language   deadline 1.5 s
   └─(b) emotion2vec+(audio)           ─▶ affect                   deadline 0.4 s   (parallel with a)
                      │
                      ▼  (a) done  (b) joins if ready, else it is attached to the NEXT turn
            BrainClient.reply(prefix + <now> + transcript)  stream
                      │
                      ▼
   ControlTagParser ─▶ ClauseSegmenter ─▶ TTS ─▶ 0x02 frames
```

- **`HEAR_MODE` is always `transcript_first`.** The brain can't take audio, so parallel hear (D-25) does not exist in the POC. The transcript is the user turn; the audio is never sent.
- **ASR routing** (plan §4.2): Whisper turbo gives text and a language probability; if the language is `ta`, or the probability is < 0.7, the IndicConformer result is used. The decision is made on the whole utterance (no streaming ASR in the POC).
- **History rule** simplifies: the history is text from the start. If ASR fails, the turn gets `"[voice message, transcript unavailable]"` and the memory extractor skips it (as in plan §6.3).
- **Latency:** the API adds a network round trip and a time to first token that a local llama.cpp slot doesn't have. See §5 for the targets.

### 4.2 Think and look turns

- **`[think]`** keeps the same user experience (spoken ack ≤ 0.8 s, answer ≤ 5 s). The brain interface exposes `reply(mode="reflex"|"think")`. On a hosted API, think means the larger model tier and/or the provider's extended-thinking option, chosen by config (`BRAIN_MODEL_THINK`). The 4.5 s deadline and the "short answer now" re-issue remain.
- **`[look]`** no longer re-issues with an image. The `request_keyframe` round trip stays (600 ms), but the keyframe goes to the **local VLM**, which answers the brain's visual question as text: `GlanceStage.ask(keyframe, question) → text`. The brain's re-issue then carries that text in `<now>`. If the camera is off or the VLM times out, the same "can't see right now" path (E14) applies.
- Tag parsing, first-8-tokens rule and single re-issue are unchanged.

### 4.3 Perception and glance

- Face, pose and `PerceptState` are untouched (browser, local).
- The periodic glance (plan §6.6, §10.3) runs on the local VLM with the same JSON schema (plan §7.5). Output is a `SceneNote` text. **Only that text** can reach the brain.
- The local VLM is smaller than E4B, so `GLANCE` accuracy is lower. Gate G1h measures it (S5 target stays 80%); if it fails, glance runs less often and the persona is told to treat scene notes as hints.

### 4.4 Memory jobs

- Extraction (plan §7.6), the profile job, and nightly reflection (user-model §5) call `BrainClient` with the **utility** tier (`BRAIN_MODEL_UTIL`, a smaller and cheaper model, schema-constrained JSON).
- `MEMORY_JOBS_BRAIN=api|local|off`, default `api` in the POC. `off` keeps storing the archive but stops extraction and reflection (memory stays verbatim-only, no facts or insights). `local` uses the `local-brain` service when it is running.
- These jobs batch many turns, so they are the largest volume of archive text sent out. They respect the same egress rules (§7).

### 4.5 Caching and prompt layout

The cache-stable layout (D-28, plan §7.1) is unchanged on purpose: persona and profile first, then append-only history, then `<now>`, then the user turn. It is what makes provider prompt caching work (the provider caches the prefix), so it keeps cost and time to first token down, and it keeps the swap-back neutral.

## 5. POC targets (D-53)

The v4.0 targets (plan §1) assumed an on-device brain. The POC adjusts only the ones that depend on the brain:

| # | Target | v4.0 (local) | POC (hybrid) |
|---|---|---|---|
| S1 | End of speech → first audio, reflex | median ≤ 1.0 s, p90 ≤ 1.5 s | **median ≤ 1.8 s, p90 ≤ 2.8 s** [est; measured at G0h, then tightened] |
| S2 | Think turns | ack ≤ 0.8 s, answer ≤ 5 s | **unchanged** (the ack is pre-rendered, so it doesn't wait for the API) |
| S5 | Vision | ≥ 80% | unchanged, measured on the local VLM |
| S6 | Stability | VRAM ≤ 5.9 GB peak | unchanged (much more headroom) |
| S7 | Degradation | killing `tts` or `llm` gives a response ≤ 3 s | unchanged; "llm" now means the API (E33–E35) |
| S8 | Privacy | nothing leaves; no pixels persisted | **replaced** by the egress rules in §7 |
| S3, S4, S9, S10 | language mirroring, recall, total recall, friend | | unchanged |

Budget for S1 [est]: Smart Turn + ASR 0.5–0.8 s, API time to first token 0.5–1.0 s (India to the provider region, plus the model), TTS first audio 0.25 s. If the measured median is over target, in this order: smaller reflex model, shorter reflex output cap, ASR on a smaller model for English, then relax the target and record it.

## 6. The swap-back plan (D-52)

The point of the POC is a clean swap. Rules that make it clean:

1. **`BrainClient` is an interface** (`backend/core/brain/`): `reply()`, `utility_json()`, `capabilities` (`audio_in`, `image_in`, `extended_thinking`, `prompt_cache`). Providers: `anthropic` (default for the POC), `openai_compat` (any OpenAI-style endpoint, including the local `llm` service), `local_llama` (llama.cpp with slots). The pipeline depends only on the interface.
2. **`HearStage` and `GlanceStage` are interfaces too** (plan §4.2). `NativeAudioHear` and "glance by brain" exist only as providers that need `audio_in` / `image_in`. When the swap picks Profile A (Gemma 4 E4B hears and sees), those capabilities switch on and the local ASR/VLM can be turned off. If the swap picks a text-only local brain, the POC's ASR and VLM simply stay.
3. **One fake brain** for tests (plan §19): a configurable-latency mock that speaks the same interface, so every E-row test runs without a network.
4. **Swap procedure** (phase PS in the checklist):
   1. Start the candidate: `docker compose --profile local-brain up` with `BRAIN_PROVIDER=local_llama`.
   2. Run the dialog set, the recall probes and the G10 friend rubric **against both** brains with the same seed set (the API result is the baseline).
   3. **Gate G11 (swap parity):** the local brain is accepted if dialog rubric mean ≥ 90% of the API baseline, S1 passes at the v4.0 target, VRAM ≤ 5.9 GB, and the G10 rubric still passes. 
   4. Candidates, in order: Profile A (Gemma 4 E4B, hears and sees: also re-runs G1 and G2) → Qwen3.5-4B text-only (with the POC's ASR and VLM kept; VRAM re-measured, it may not fit with Whisper) → the existing Qwen3-4B-Instruct-2507 (v3's model; known to fit).
   5. On pass: `BRAIN_PROVIDER=local_llama` becomes the default, the API provider stays as an opt-in provider, and a DECISIONS entry records the result.
   6. On fail: stay on the API, record why, and try the next candidate. The product is usable either way.
5. **Offline fallback.** If the API is unreachable and the `local-brain` service is up, the breaker can fail over to it (`BRAIN_FALLBACK=local`). Off by default in the POC, because the local brain isn't started by default.

## 7. Egress rules (D-51)

These apply to every request that leaves the laptop. They are code and tests, not a convention.

1. **One egress point.** Only `BrainClient` provider code calls the network. A test greps the backend for other outbound HTTP use. Model downloads stay host-side (`make models`).
2. **Text and labels only.** The request builder accepts typed text, never `bytes`. A test asserts no audio, JPEG, RIFF, base64 image or embedding vector can be serialised into a request body.
3. **Egress log.** Every request is recorded in `egress_log` (`ts, turn_id, purpose, provider, model, bytes_out, tokens_in, tokens_out, cost_estimate`, plus a SHA-256 of the body, **not** the body). The Notebook "Settings" tab shows totals and the last 50 calls, so Lebi can see what was sent and how much.
4. **Provider terms.** Use a provider and account setting that doesn't train on API data, and record the retention terms in DECISIONS when the provider is chosen (B-6). Lebi, not Claude, owns the account and key. The key lives in `.env` as `BRAIN_API_KEY`, never in git, logs or the egress log.
5. **Kill switch.** `BRAIN_ENABLED=false` (and a toggle in Settings) stops all outbound calls at once; Lyra answers with canned lines and text mode until the local brain or the API is back.
6. **Memory jobs gate.** `MEMORY_JOBS_BRAIN=off` is a one-line way to keep the archive from being sent out in batches.
7. **Sensitive turns.** The healthy-companion crisis path and anything Lebi marks private (`/private`, or a "don't send this" toggle for the session) is answered with `BRAIN_PRIVATE_MODE`: local brain if available, else a canned, non-LLM supportive line with the Tele-MANAS 14416 mention. [Scope: the toggle is P7-sized; in the first POC pass only the session-level kill switch exists.]
8. **Spend cap.** `BRAIN_DAILY_USD_CAP` (default set in `.env.example` by Lebi). At the cap, the breaker opens with a visible reason and the same degraded path as an outage (E34).

## 8. New and changed configuration

| Var | Default | Meaning |
|---|---|---|
| `BRAIN_PROVIDER` | `anthropic` | `anthropic` \| `openai_compat` \| `local_llama` (swap target) |
| `BRAIN_API_KEY` | empty | in `.env` only |
| `BRAIN_BASE_URL` | provider default | for `openai_compat` or a proxy |
| `BRAIN_MODEL_REPLY` | a small fast tier | reflex replies [est: Claude Haiku-class] |
| `BRAIN_MODEL_THINK` | a larger tier | `[think]` turns [est: Claude Sonnet-class] |
| `BRAIN_MODEL_UTIL` | the small tier | extraction, profile, reflection (JSON) |
| `BRAIN_ENABLED` | `true` | kill switch (§7.5) |
| `BRAIN_FALLBACK` | `none` | `none` \| `local` |
| `BRAIN_DAILY_USD_CAP` | set by Lebi | spend cap (§7.8) |
| `BRAIN_TTFT_TIMEOUT_S` | `3.0` | → canned line (replaces `LLM_TTFT_TIMEOUT_S`) |
| `MEMORY_JOBS_BRAIN` | `api` | `api` \| `local` \| `off` |
| `HEAR_MODE` | `transcript_first` | `parallel` only exists with an `audio_in` brain |
| `PROFILE` | `H` | `H` = POC hybrid, `A` / `B` = plan §4 |
| `GLANCE_PROVIDER` | `local_vlm` | `local_vlm` \| `brain` (needs `image_in`, and is **refused** while `BRAIN_PROVIDER` is a cloud provider unless `GLANCE_ALLOW_CLOUD_IMAGES=true`) |

Model names above are placeholders for tier choice; the exact IDs are set in `.env.example` at P2H and recorded in the egress log.

## 9. New failure rows (E33–E36)

| # | Failure | Detection | Response | User sees | Recovery |
|---|---|---|---|---|---|
| E33 | No network, DNS or TLS failure | connect error | breaker; `lag`/`down` canned line (E10/E11); if `BRAIN_FALLBACK=local` and it is up, use it | spoken + banner "brain offline" | half-open probe |
| E34 | API auth error, rate limit or spend cap | 401 / 429 / cap hit | 401: stop retrying, banner "check the API key". 429: back off with jitter, then breaker. Cap: breaker until midnight or until raised | banner with the reason | automatic (429); manual (key, cap) |
| E35 | API slow or mid-stream stall | TTFT deadline 3.0 s; no token for 4 s | cancel and play `lag_{lang}`; one retry on the same prompt; then breaker | "give me a sec" | probe |
| E36 | Provider returns a refusal or empty text | empty or refusal pattern | retry once with the persona's "answer briefly" instruction; else canned "not sure how to say that" and skip the turn in memory | spoken | — |

Rows E8 (E4B rejects audio) and the E4B parts of E10–E14 map to the ASR or the brain provider as described above.

## 10. Honest costs and risks

| Risk | Why it matters | Mitigation |
|---|---|---|
| Privacy: the brain sees his words and what he's told it, and over time the archive text | Lebi's goal was total local storage. Sending that text to a third party is a real change | §7, egress log, kill switch, memory-job switch, provider terms, short POC window. His call; he made it |
| Latency worse than local | S1 target is relaxed for the POC | §5; measure at G0h |
| Internet dependency (and India-region latency spikes) | A voice friend that lags or drops is worse than none | breakers, canned lines, optional local fallback |
| API cost | an always-on companion with a growing prefix | prompt caching, small reply tier, spend cap, per-day totals in Settings |
| Local VLM weaker than E4B at scene and activity | vision accuracy and "never claims to see something absent" | G1h; scene text marked with its age and confidence; persona rule unchanged |
| Tamil ASR quality | now it is the whole hearing path | IndicConformer on TA/mix; G2 is re-run on the POC ASR |
| The POC becomes permanent | cheap to leave as is | phase PS and gate G11 are on the checklist; the API provider stays optional, not default, after the swap |
| Provider behaviour changes (model updates, deprecations) | persona and style tuning drift | pin model IDs; run the dialog set on each change |
| Lebi's data in logs | prompts contain personal text | the egress log stores sizes and hashes, not bodies; `logs/` never holds prompts at INFO |

## 11. Phase placement

See `checklist.md` (phases PH and PS) and plan §21. In short: **P0 → P1 → P2H (brain interface + local hear/see) → P3 → P4 → (P5 ∥ P6) → P7 → P8 → P9H (POC soak) → PS (swap-back, G11) → P9 (v4.0 release)**. P2 is split: P2H builds the interfaces and the POC providers; the E4B-specific parts of P2 move to PS.
