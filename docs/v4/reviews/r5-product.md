# Architecture review R5: UI/UX, companion behaviour, operations, testing, migration

**Reviewed:** `docs/v4/system-design.md` at commit 5db2dc3 · **Reviewer:** Antigravity worker, model `gemini-4-hydrogen-medium`, run `20261207-104146-283b` task `r5-product` (1m12s) · **Date:** 2026-12-07
**Brief:** review the whole design, deepest on: ui/ux, companion behaviour, operations, testing, migration. Positives, negatives, issues with severity, weak points, missing pieces.
**Status:** raw reviewer output, unedited. Triage and responses: [triage.md](triage.md).

> Reviewed docs/v4/system-design.md against existing backend/frontend/migration code, focusing on UI/UX, companion behaviour, operations, testing, and the M0-M8 migration plan. Identified 2 critical and 5 major design/operational breakages, weak assumptions, and missing test/ops pieces.

1) Positives
- Clean process split (`core` no-torch, `engine` GPU owner, `edge` Caddy) fixes A1/A2/A7 (`docs/v4/system-design.md` §4-6).
- Monotonic `turn_epoch` + `SystemFrame`/`DataFrame` separation (§5.2) eliminates late-token races on barge-in.
- WebRTC `aiortc` (§3 D-58) enables speaker barge-in with half-duplex fallback (§5.4).
- Single SQLite writer, backup-before-migration, and 8k local-brain prompt budget (§7.3, §9) make G11 realistic.

2) Negatives
- UI/UX regressed vs `docs/v4/ui-redesign.md`: dropped `prefers-reduced-motion`, keyframe shutter indicator, perception dismissal ("not tired"), and mobile text-input affordance.
- `brain-local` sits outside `engine` VRAM ledger (§4, §6), breaking the 6 GB budget on failover.
- Migration plan (§19) breaks the app at M5-M6 before M7 updates `web/`.

3) Issues and breakages
- [Critical] §4/§4.1: `edge` (bridge `lyra`) cannot reach `core` (`host` network) on `127.0.0.1` or Docker DNS; `/api`, `/rtc`, `/ws` proxying fails. Fix: run `edge` on `host` network or add `host-gateway`.
- [Critical] §12/§11.2: Mobile UI lacks a touch button to open text input when Hear fails (F6), and `mic_lost` (F19) is missing from §11.2 client messages. Fix: add mobile text/quiet controls and `mic_lost`/`end_session` schemas.
- [Major] §5.4/§13 F23: Parallel `utility_json` safety check races Responder audio; crisis turns still enter `messages` and get extracted by jobs. Fix: run keyword check synchronously, gate Responder on ambiguous turns, tag crisis rows `exclude_from_memory`.
- [Major] §5.4/§7.2: `EagerEndOfTurn` speculation runs mutating tools (`remember`, `forget`, `look`) before `UserStoppedSpeaking` confirms. Fix: defer tool side effects until confirmed turn-end.
- [Major] §5.4/§13 F25: `UserState.away` triggers after 15 s with "no face present", but camera defaults off (§10), permanently blocking initiative. Fix: apply face-absence `away` only when camera is on.
- [Major] §6: Resident ASR (1.5 GB) + Indic-Mio (1.7 GB) + `brain-local` (4B ~3 GB) exceeds 6 GB VRAM. Fix: put `brain-local` under `engine` VRAM ledger and force CPU TTS (Kokoro/Piper) during failover.
- [Major] §19: M5 removes `ws.py` v4 before M7 builds the v5 frontend. Fix: keep v4 WS adapter until M7.

4) Weak points and risky assumptions
- mDNS `<laptop>.local` + Caddy internal CA root cert friction on iOS/Android (§11.1).
- Single-language TurnDetector lock (§5.3) mis-endpoints Tanglish code-switching.
- Chrome fake-mic E2E (§17) never tests real acoustic echo or `aec_warmup`.

5) Missing pieces
- `vitest` frontend hook/worker tests (`frontend/package.json` has it, §17 omits it) and `004` migration snapshot tests.
- Retention/rotation for `data/traces/*.jsonl` (§14).
- Rollback plan for `004` table drops (§9, §19).
