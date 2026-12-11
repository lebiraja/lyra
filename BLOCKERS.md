# BLOCKERS

What is waiting on a person. Add an item the moment something blocks and remove it when it unblocks. Mirror each item with a `blocked` GitHub label.

| # | Blocked item | Waiting on | What unblocks it | Since |
|---|---|---|---|---|
| B-1 | D-1 VRAM profile: Profile A chosen (D-23/D-38), needs confirmation (#47) | **Lebi** (sign-off) | G0 report showing Profile A ≤ 5.6 GB | 2026-11-10 |
| B-2 | Eval reference transcripts (G2) and turn-end labels (G5) (#33) | **Lebi** (correct ~15 min of transcripts in the review tool, ~1–1.5 h; spot-check 100 turn clips, ~15 min). Voice comes from `~/Projects/voice-auth` and images from open datasets (D-22) | `eval/audio/refs.csv` + turn labels | 2026-11-10 (narrowed 2026-11-11) |
| B-3 | Gated weights, needed only if a fallback is triggered (Indic-Speak / Indic-Transcribe) (#38) | **Lebi** (accept the HF licence, put `HF_TOKEN` in `.env`) | Licence accepted | 2026-11-10 (now conditional) |
| B-7 | Memory-job egress default (D-51): `MEMORY_JOBS_BRAIN=api` sends archive text to the provider in batches; confirm or choose `off` (#32) | **Lebi** | A yes/no (the POC default stays `api` until he says otherwise, so P6 isn't blocked) | 2026-12-04 |
| B-5 | Audio archive default (D-48): keep `ARCHIVE_AUDIO=false` or turn it on | **Lebi** (privacy choice; the default stays off until he says otherwise, so P6 isn't blocked) | A yes/no | 2026-11-24 |
| B-8 | Spike S-1 on the phone (M0): install Caddy's internal root CA and test the PWA mic + WebRTC over the LAN (#23) | **Lebi** (phone in hand, ~10 min) | Root CA installed on the phone | 2026-12-07 |
