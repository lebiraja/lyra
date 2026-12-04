# BLOCKERS

What is waiting on a person. Add an item the moment something blocks and remove it when it unblocks. Mirror each item with a `blocked` GitHub label.

| # | Blocked item | Waiting on | What unblocks it | Since |
|---|---|---|---|---|
| B-1 | D-1 VRAM profile: Profile A chosen (D-23/D-38), needs confirmation | **Lebi** (sign-off) | G0 report showing Profile A ≤ 5.6 GB | 2026-11-10 |
| B-2 | Eval reference transcripts (G2) and turn-end labels (G5) | **Lebi** (correct ~15 min of transcripts in the review tool, ~1–1.5 h; spot-check 100 turn clips, ~15 min). Voice comes from `~/Projects/voice-auth` and images from open datasets (D-22) | `eval/audio/refs.csv` + turn labels | 2026-11-10 (narrowed 2026-11-11) |
| B-3 | Gated weights, needed only if a fallback is triggered (Indic-Speak / Indic-Transcribe) | **Lebi** (accept the HF licence, put `HF_TOKEN` in `.env`) | Licence accepted | 2026-11-10 (now conditional) |
| B-4 | Memory v4 schema migrations `002` + `003` (archive/user model) (Phase **P6**) | **Lebi** (approval; migrations need sign-off) | Review of the migration PR | not started |
| B-6 | Brain API provider for the POC (D-49): choose the provider, create the account and key, confirm no-training/retention terms, set `BRAIN_DAILY_USD_CAP` (P2H) | **Lebi** (account, key in `.env`, spend cap) | Provider named + key in `.env` | 2026-12-04 |
| B-7 | Memory-job egress default (D-51): `MEMORY_JOBS_BRAIN=api` sends archive text to the provider in batches; confirm or choose `off` | **Lebi** | A yes/no (the POC default stays `api` until he says otherwise, so P6 isn't blocked) | 2026-12-04 |
| B-5 | Audio archive default (D-48): keep `ARCHIVE_AUDIO=false` or turn it on | **Lebi** (privacy choice; the default stays off until he says otherwise, so P6 isn't blocked) | A yes/no | 2026-11-24 |
