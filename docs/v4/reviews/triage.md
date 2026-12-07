# Architecture review triage (2026-12-07)

Five Antigravity reviewers read `docs/v4/system-design.md` at commit `5db2dc3` with a minimal brief (run `20261207-104146-283b`): two on `gemini-4-hydrogen-high` ([r1-overall](r1-overall.md), [r2-realtime](r2-realtime.md)), three on `gemini-4-hydrogen-medium` ([r3-data](r3-data.md), [r4-security](r4-security.md), [r5-product](r5-product.md)). Their outputs are kept unedited. This file records what Claude checked, what was accepted, and where the design changed (system-design v1.1, D-67).

**Verified against code before acting:** `backend/core/brain/egress.py:17` allows only `system/user/assistant` roles (tool calls would be rejected); `backend/core/vad.py:10` needs 512-sample (32 ms) frames, not 20 ms; `backend/memory/jobs.py:31` retries 3 times, not 5; `backend/memory/search.py:1,133` uses `edges` for 1-hop retrieval; `docker-compose.v4.yml:48` publishes `2000` on all interfaces.

## What the reviewers agreed was good

All five called out the same strengths: the `core`/`engine` split (model crashes no longer kill sessions), turn epochs instead of ad-hoc task cancelling, the single DB writer, archive-as-truth with rebuildable projections, pixels staying in the browser, and the 8k prompt budget that keeps the local-brain swap realistic.

## Findings and decisions

Severity is the reviewers'. **Raised by** counts how many of the five found it independently.

| # | Finding | Sev. | Raised by | Verdict | Change (system-design v1.1) |
|---|---|---|---|---|---|
| 1 | `edge` on the bridge network can't reach `core` on host networking at `127.0.0.1` | critical | 5/5 | **Accepted** | `edge` also runs on host networking; Caddy binds `:443` (LAN) and `127.0.0.1:2000`; `core` binds `127.0.0.1:2324` only (§4, §4.1). |
| 2 | `brain-local` sits outside the VRAM ledger; GPU failover OOMs next to ASR + TTS | critical | 5/5 | **Accepted** | Engine **profiles**: H (API brain, no local GPU brain) and L (local brain, ledger reserves its VRAM, TTS drops to CPU). In profile H, failover is canned + honest, not local (§6.1, F1). |
| 3 | `Interrupt` bumps the epoch, which discards the speech that false-interruption resume needs | critical | 3/5 | **Accepted** | Split into `PauseSpeech` (system frame, keeps queued sentences) and `ConfirmInterrupt` (epoch++). Epoch only moves when words arrive (§5.2, §5.4). |
| 4 | Archive subscribes through a lossy bounded bus, so turns can be dropped | critical | 1/5 | **Accepted** | Two delivery classes: durable writes go straight to the DB writer as commands; the bus is best-effort for non-critical subscribers only (§5.5). |
| 5 | Client `playback` marks don't map onto a WebRTC audio track, so `spoken_text` can't come from the client | critical | 2/5 | **Accepted** | `spoken_text` is computed server-side from paced `AudioOut` frames minus a jitter allowance; on interrupt the server sends `audio_stop` and the client flushes (§5.3, §11.2). |
| 6 | Speculative replies can run side-effecting tools before the turn is confirmed | critical/major | 3/5 | **Accepted** | During speculation only text tokens are produced; the first tool call holds until confirmation; no side effects while speculating (§5.4, §7.2). |
| 7 | `egress.py` rejects `tool` roles and `tool_calls`, so D-62 can't work as coded | critical/major | 3/5 | **Accepted** | M1 extends `egress.py` to validate tool definitions, calls and results while keeping the binary/vector checks (§7.1, §19). |
| 8 | Device-token check drawn in `edge`, but `edge` has no DB | major | 3/5 | **Accepted** | Auth lives in `core`; `edge` only does TLS, static files, header hygiene. Diagram fixed. |
| 9 | `localhost:2000` auto-pair is open to CSRF / cross-site WebSocket hijack; forwarding headers could be spoofed | critical | 2/5 | **Accepted** | No silent auto-pair: the laptop pairs once with an on-screen confirm. `Origin` allowlist; `core` ignores client forwarding headers; `2000` bound to `127.0.0.1`. Token moves to an HttpOnly SameSite=Strict cookie (§11.1). |
| 10 | Smart Turn placement contradicts itself (core in §5.3, engine `/turn` in §6); 20 ms frames are wrong for Silero; Smart Turn at frame rate would saturate the CPU | major | 1/5 | **Accepted** | VAD and Smart Turn both run in `core` on a CPU executor (onnxruntime, no torch); VAD on 32 ms frames; Smart Turn evaluated only at pauses, stride 150 ms. `/turn` removed from `engine` (§5.3, §6). |
| 11 | SER (`/ser`) has no caller in the pipeline | major | 2/5 | **Accepted** | Hear calls `/asr` and `/ser` in parallel on the same utterance; SER has a 300 ms deadline and never blocks the reply (§5.3). |
| 12 | TTS outputs 24 kHz but WebRTC sends 48 kHz Opus; no resampler stated | major | 1/5 | **Accepted** | Explicit resample stage in `AudioOut` (24/22.05 kHz → 48 kHz) (§5.3). |
| 13 | `away` needs "no face present", but the camera is off by default, so initiative never fires | major | 1/5 | **Accepted** | Face absence counts only when the camera is on; otherwise `away` is shared silence plus tab hidden (§5.4). |
| 14 | `remember` writing `core_blocks` directly breaks archive-as-truth and the frozen prompt cache | major | 3/5 | **Accepted** | `remember` writes a fact with `source_turn_id`; blocks are projected by jobs and refresh at the next session; mid-session the new fact shows as a `memory:` line in `<now>` (§7.2, §8). |
| 15 | Retrieval filters only `valid_to IS NULL`, so retracted facts leak; async `forget` purge leaves forgotten text searchable | major | 1/5 | **Accepted** | Filter `valid_to IS NULL AND retracted_at IS NULL`; `forget` purges FTS and vectors synchronously in the same write; backups age out in 7 days (stated) (§8). |
| 16 | Live tool writes queue behind `VACUUM INTO` / batch embeds on the single writer | major | 1/5 | **Accepted** | Priority writer queue (live > jobs > maintenance); backups run in a thread outside live turns (§5.1, §9). |
| 17 | Table count wrong (said 20, listed 22); dropping `edges` breaks 1-hop search; `perception_minutes` dropped without replacement | minor | 1/5 | **Accepted** | Count fixed to 22; `facts.object_entity_id` replaces `edges` and search hops through facts; minute summaries become `observations` rows (§9). |
| 18 | No history-summarisation job, and summarising breaks the block-3 cache | minor | 1/5 | **Accepted** | `summarize_history` job runs only when history passes 85% of its budget; one cache miss per summarisation is accepted and logged (§7.3, §8). |
| 19 | Barge-in doesn't abort engine `/tts` or `/see` work | minor | 2/5 | **Accepted** | `ConfirmInterrupt` cancels in-flight engine HTTP streams (§5.4, §6). |
| 20 | 1.5 s AEC warm-up + 400 ms minimum blocks barge-in for ~1.9 s | weak point | 2/5 | **Accepted** | Default warm-up 0.5 s; the real value is measured in spike S-1 (§5.4). |
| 21 | Crisis check races the reply; crisis turns get extracted into memory | major | 1/5 | **Accepted** | Synchronous keyword/phrase check before the Responder starts; turns flagged `exclude_from_memory`; the brain-based check is advisory and off the critical path (F23). |
| 22 | Mobile UI has no text-input button; `mic_lost`, `end_session`, `hello.takeover` missing from the protocol | critical/minor | 2/5 | **Accepted** | Added to §11.2 and §12. |
| 23 | Regressions against `ui-redesign.md`: reduced motion, keyframe shutter indicator, dismissing a wrong perception ("I'm not tired") | major | 1/5 | **Accepted** | Added to §12 and §10. |
| 24 | M5 removes the v4 WebSocket before M7 builds the new UI, so the app breaks between them | major | 1/5 | **Accepted** | The v4 WS adapter stays until M7 lands (§19). |
| 25 | A VLM OOM can poison the shared CUDA context | weak point | 1/5 | **Accepted** | Lazy models (VLM) run in a child process of `engine`; an OOM kills only the child (§6). |
| 26 | Tamil path (700 ms silence + Whisper + IndicConformer + TTS) won't meet S1 | weak point | 2/5 | **Partly** | Kept S1 for English; added a per-language Tamil target to be set at G0h, and IndicConformer runs only when Whisper's Tamil confidence is low (§20). |
| 27 | Rate-limit `/pair`; token expiry/rotation; auth transport for `/api` and `/ws/text` | missing | 1/5 | **Accepted** | 5 attempts then 10 min lockout; tokens rotate on use after 30 days; cookie auth on every route (§11.1). |
| 28 | Strict CSP; self-host fonts and MediaPipe WASM | missing | 1/5 | **Accepted** | §12, §15. |
| 29 | Browser should refuse `keyframe_request` unless the user turned the camera on | minor | 1/5 | **Accepted** | §10. |
| 30 | Bluetooth switch mid-session changes AEC but `hello.aec` is never refreshed | missing | 1/5 | **Accepted** | `client_caps` message on `devicechange` (§11.2, F31). |
| 31 | Same-device reconnect locked out until ICE times out | missing | 1/5 | **Accepted** | Reconnect with the same device token replaces the stale connection immediately (§5.6). |
| 32 | Trace retention; vitest; migration snapshot and rollback tests | missing | 2/5 | **Accepted** | 30-day trace retention; vitest listed; 004 rollback = restore the pre-migration backup, covered by a test (§9, §14, §17). |
| 33 | `coturn` must be authenticated and LAN-only if used | missing | 1/5 | **Accepted** | §4.1. |
| 34 | `lyra.db` and backups are unencrypted at rest | weak point | 1/5 | **Rejected (noted)** | Single-user laptop: rely on full-disk encryption (LUKS) rather than SQLCipher, which would complicate sqlite-vec. Recorded in §15 as a recommendation to Lebi. |
| 35 | Use one data channel instead of `control` + `keyframe` | minor | 1/5 | **Rejected** | The race they describe is already handled by `req_id`; a separate reliable channel keeps large JPEGs from blocking control messages. |
| 36 | Token in the `/rtc/offer` body forces `localStorage` | weak point | 1/5 | **Accepted** | Superseded by #9 (cookie). |
| 37 | mDNS `.local` and the Caddy internal CA are painful on phones | weak point | 3/5 | **Kept as risk** | Documented install steps; spike S-1 tests it on Lebi's phone; fallback is the laptop's LAN IP with the same CA (§20). |

## Outcome

Of 37 findings: 33 accepted, 1 partly accepted (#26), 1 kept as a measured risk (#37), 2 rejected (#34 noted as a recommendation, #35). The biggest structural changes: both `edge` and `core` on host networking, engine profiles for VRAM (no GPU failover to a local brain in the POC), interruption split into pause and confirm, durable archive writes outside the event bus, and cookie-based device auth with no silent auto-pair.
