# Architecture review R4: Security, privacy, LAN access, pairing, egress

**Reviewed:** `docs/v4/system-design.md` at commit 5db2dc3 · **Reviewer:** Antigravity worker, model `gemini-4-hydrogen-medium`, run `20261207-104146-283b` task `r4-security` (1m06s) · **Date:** 2026-12-07
**Brief:** review the whole design, deepest on: security, privacy, lan access, pairing, egress. Positives, negatives, issues with severity, weak points, missing pieces.
**Status:** raw reviewer output, unedited. Triage and responses: [triage.md](triage.md).

> Completed a read-only security, privacy, LAN access, device pairing, and egress review of docs/v4/system-design.md against backend/core/brain/egress.py. Identified two critical networking/auth boundary breakages, two major compatibility/VRAM issues, and missing pairing/egress hardening details.

1) Positives
- Isolating ML/GPU in `engine` (`127.0.0.1:2330`) and `core` without torch (D-60, §4) prevents model OOMs from dropping active sessions.
- Deterministic turn epochs (§5.2), single SQLite writer (§5.1, §9), and hashed 32-byte device tokens (§11.1, §15) are sound primitives.
- Browser-side MediaPipe blendshapes (§10) and `egress.py` payload validation (`build_request`, `backend/core/brain/egress.py:113-150`) meaningfully restrict raw media egress.

2) Negatives
- Host-networked `core` vs bridge-networked `edge` breaks routing and security boundaries (§4, §4.1).
- `localhost` auto-pairing without origin/proxy controls undermines device pairing (§11.1).
- `brain-local` has no VRAM coordination with `engine` on a 6 GB GPU (§4, §6).

3) Issues and breakages
- [Critical] §4, §4.1: `edge` (bridge `lyra`) cannot reach `core` (host) at `127.0.0.1:2324` because container loopback is isolated. Binding `core` to `0.0.0.0:2324` exposes unauthenticated HTTP on the LAN, bypassing Caddy TLS. Fix: bind `core` to the Docker bridge gateway IP only (or a shared Unix socket) and firewall `2324` on LAN interfaces.
- [Critical] §4, §11.1: `localhost:2000` (HTTP, no TLS) auto-pairs. Without strict `Origin`/CORS/Host checks and stripping `X-Forwarded-For` in Caddy, any malicious browser tab can CSRF/CSWSH `localhost:2000` to read transcripts or trigger `look`, and LAN clients can spoof `127.0.0.1` if `core` trusts forwarding headers. Fix: enforce exact `Origin` allowlists, require explicit confirmation even on `localhost`, and strip/overwrite forwarding headers at `edge`.
- [Major] §3 D-62, §7.1 vs `backend/core/brain/egress.py:17,87-110`: `_ALLOWED_ROLES` (`{"system","user","assistant"}`) and `_normalize_message` reject `tool` roles and `tool_calls` keys with `EgressViolation`. Fix: extend `egress.py` to validate tool schemas/calls/results while keeping binary/vector checks.
- [Major] §4, §6: `brain-local` (4B) runs outside `engine`'s VRAM ledger; alongside Whisper (1.5 GB) + Indic-Mio (1.7 GB), GPU failover will OOM 6 GB VRAM. Fix: include `brain-local` in `engine`'s VRAM budget or pin it to CPU/unload `engine` GPU models on failover.
- [Minor] §10, §11.2: `keyframe_request` relies on `core`/LLM restraint; prompt injection in `<now>` (F24) can trigger `look` and send SmolVLM2 scene text to Gemini. Fix: browser must reject `keyframe_request` unless camera is enabled by user gesture.

4) Weak points & risky assumptions
- Caddy `tls internal` + `.local` mDNS (§20) frequently fails on Android/iOS PWAs and WebRTC without manual OS cert trust.
- Token in `/rtc/offer` JSON body (§11.1) forces JS-readable storage (`localStorage`), exposing long-lived tokens to XSS.
- Unencrypted `data/lyra.db` and `data/backups/` (§9) store verbatim transcripts and `devices.token_hash` in plaintext.

5) Missing pieces
- Rate-limiting/lockout on `/pair` 5-minute codes (§11.1, F30).
- Auth transport spec for `/api/*` and `/ws/text` (avoid query-string tokens), plus token expiry/rotation.
- Strict CSP and self-hosted fonts/MediaPipe WASM in `edge` so no third-party requests leak metadata.
- `coturn` auth/LAN-only binding if S-1 falls back to TURN (§4.1).
