# Architecture review R3: Memory, database, jobs, brain/tool contract

**Reviewed:** `docs/v4/system-design.md` at commit 5db2dc3 · **Reviewer:** Antigravity worker, model `gemini-4-hydrogen-medium`, run `20261207-104146-283b` task `r3-data` (1m53s) · **Date:** 2026-12-07
**Brief:** review the whole design, deepest on: memory, database, jobs, brain/tool contract. Positives, negatives, issues with severity, weak points, missing pieces.
**Status:** raw reviewer output, unedited. Triage and responses: [triage.md](triage.md).

> Critically reviewed docs/v4/system-design.md against existing migrations (001-003) and backend memory/brain modules, identifying critical networking, speculative tool-execution, egress/tool-contract, memory consistency, and VRAM budget issues.

1) Positives
- Splitting `core` (no torch) from `engine` (GPU owner) and replacing `pipeline.py` (780L) + `_busy` with epoch-stamped frames (§5.2) fixes A1/A7/A10.
- `BrainPort` + `egress.py` + `BrainCapabilities` (§7.1) isolates API vs local 4B limits (D-63).
- Single DB writer task (§5.1) eliminates SQLite lock contention.

2) Negatives
- Memory/schema specs drift from `backend/migrations/002_memory_v4.sql` and `003_archive_user_model.sql`.
- Tool calling, speculative replies, and `brain-local` VRAM ignore concurrency and failure paths.

3) Issues and breakages
- [Critical] §4/§4.1: `edge` (bridge `lyra`) proxies to `core` (`host` network, `127.0.0.1:2324`). Inside `edge`, `127.0.0.1` is `edge`, so all requests fail. Fix: bind `core` to bridge gateway IP or use `host.docker.internal` + `extra_hosts`.
- [Critical] §5.4/§7.2: `EagerEndOfTurn` starts `Responder` speculatively, while tools (`remember`, `set_reminder`, `look`) mutate DB/GPU. Resumed speech discards the reply post-mutation. Fix: disable/buffer side-effecting tools until `UserStoppedSpeaking`.
- [Critical] §7.1/§7.2: `BrainMessage` (`backend/core/brain/base.py:29`) and `_ALLOWED_ROLES` (`egress.py:17`) forbid `role="tool"` and `tool_calls`, breaking multi-step tool loops. Fix: allow tool messages while keeping binary/vector checks.
- [Major] §8: `remember` writes `core_blocks` directly, violating archive source-of-truth (`backend/memory/rebuild.py:43` wipes derived layers), racing `profile`, and staying invisible to frozen Block 2 (§7.3). Fix: write `facts` with `source_turn_id`, then project.
- [Major] §8/§9: Retrieval filters `valid_to IS NULL`, leaking facts with `retracted_at IS NOT NULL` (missing in `002_memory_v4.sql:16-34`). Async 1-min `forget` purge (§8) leaves FTS/vec returning forgotten turns. Fix: filter `valid_to IS NULL AND retracted_at IS NULL`; purge FTS/vec synchronously (`forget.py:106`).
- [Major] §5.1/§7.2/§9: Single DB writer queues `remember`/`set_reminder` (100 ms timeout) behind `VACUUM INTO` or batch `embed`. Fix: priority writer queue (live > jobs).
- [Minor] §9: Claims `29→20 tables`, lists 22; drops `edges` (breaks `search.py` 1-hop) and `perception_minutes` without replacement.

4) Weak points & risky assumptions
- §6: 6 GB VRAM fits ASR (1.5 GB) + TTS (1.7 GB) + lazy VLM (1.2 GB + 400 MB headroom), leaving no room for `brain-local` (4B Q4 ~2.5-3 GB) outside `engine` VRAM ledger.
- §8: Per-turn `extract` vs separate `reconcile` leaves contradicting facts active; `BrainUnavailable` retries burn `max 5 attempts` (`jobs.py:31` has 3).
- §7.2: `forget` confirmation relies on LLM compliance unless `Session` enforces a token.

5) Missing pieces
- No `summarize_history` job in §8 despite §7.3/F20 (and summarizing breaks Block 3 cache).
- No `Interrupt` cancellation to `engine` `/tts`/`/see` or client `keyframe`.
- No `core_blocks`/`devices`/`egress_log` DDL or `004` mapping for `insights`/`routines`.
