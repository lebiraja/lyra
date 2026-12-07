# Lyra v4 Eval Kit

Personal evaluation data under `eval/` is gitignored (only this `README.md` is tracked).
All benchmark runners live in `scripts/bench/`, `scripts/eval_import_voice.py`, and `scripts/soak.py`.

---

## 1. Input File Schemas

### `eval/audio/manifest.csv`
Produced by `scripts/eval_import_voice.py` from `~/Projects/voice-auth` using the plan §20.1 duration-match rule (`|duration_sec - actual| <= 0.5 s`; unmatched or `unknown` clips are excluded).

| Column | Type | Description |
|---|---|---|
| `file` | string | Relative path under `eval/audio/` (e.g. `raw/clip_01.wav`) |
| `lang` | `en \| ta \| mix` | Ground-truth language label |
| `duration` | float | Actual WAV duration in seconds |
| `session` | string | Source session identifier |

### `eval/audio/utts.csv`
Produced by `scripts/eval_import_voice.py` via Silero VAD segmentation (3–15 s utterances).

| Column | Type | Description |
|---|---|---|
| `utt_id` | string | Unique utterance ID (`{stem}_utt_{idx:04d}`) |
| `file` | string | Relative path under `eval/audio/` (e.g. `utts/clip_01_utt_0000.wav`) |
| `source_file` | string | Source `manifest.csv` file path |
| `lang` | `en \| ta \| mix` | Inherited language label |
| `session` | string | Inherited session ID |
| `start_sec` | float | Segment start offset in source WAV |
| `end_sec` | float | Segment end offset in source WAV |
| `duration` | float | Utterance duration in seconds (`3.0 <= duration <= 15.0`) |

### `eval/audio/refs.csv` (and `transcripts.csv`)
Used by gate `g2h` (`python -m scripts.bench.run g2h`). Can be a single CSV with all columns or two CSVs joined on `utt_id`.

| Column | Source | Description |
|---|---|---|
| `utt_id` | both | Utterance ID |
| `lang` | `refs.csv` | Reference language (`en`, `ta`, `mix`) |
| `ref` | `refs.csv` | Reference transcript |
| `pred_lang` | `transcripts.csv` | Optional predicted language ID (`en`, `ta`, `mix`) |
| `hyp` | `transcripts.csv` | ASR hypothesis transcript |

### `eval/turn/labels.csv` (Gate G5)
CSV (or JSON list) of turn-end predictions.

| Column | Type | Description |
|---|---|---|
| `id` | string | Turn segment ID |
| `expected` | `complete \| incomplete` | Ground-truth turn-end label |
| `predicted` | `complete \| incomplete` | Smart Turn model prediction |
| `latency_ms` | float | Decision latency in milliseconds |

### `eval/vision/labels.csv` (Gate G1h)
Expected scene/object/affect labels for personal vision evaluation.

| Column | Type | Description |
|---|---|---|
| `image` | string | Relative path to image/frame under `eval/vision/` |
| `dataset` | `coco \| fer2013 \| hmdb51` | Source dataset tag |
| `expected_objects` | string | Semicolon-separated objects (e.g. `person;cup;laptop`) |
| `expected_activity` | string | Expected activity label (e.g. `laugh`, `talk`, `drink`) |
| `expected_affect` | string | Expected facial affect class |

### `eval/dialog/*.yaml` (Dialog Set & Gate G11)
Multi-turn dialog scripts driven by `scripts/bench/dialog.py` (see `tests/fixtures/dialog/` for examples).

```yaml
id: en_evening
lang: en                    # en | ta | mix
title: Late evening debugging fatigue
system_hint: "Optional context or memory seed"
turns:
  - user: "I've been staring at this memory leak for three hours."
    expected_lang: en       # optional override per turn; defaults to script lang
    rubric_notes: "Brief empathy, no unsolicited lecture."
```

---

## 2. Open Vision Datasets (Manual Download Only)

Per plan §20.1 (personal eval only, never commit weights or datasets):

- **COCO val2017** (40 images with `person` + `{cup, cell phone, laptop, book}`):
  - <https://cocodataset.org/#download> (`2017 Val images [5K/1GB]` and `2017 Train/Val annotations`)
- **FER-2013** (40 test faces across 5 classes):
  - <https://www.kaggle.com/datasets/msambare/fer2013>
- **HMDB51** (30 frames across `eat`, `drink`, `laugh`, `smile`, `talk`):
  - <https://serre-lab.clps.brown.edu/resource/hmdb-a-large-human-motion-database/>

---

## 3. Running the Commands

Run inside the backend container (`docker compose exec backend ...` or `docker run --rm ... lyra-backend:latest ...`).

### Import & Segment Voice Clips
```bash
python scripts/eval_import_voice.py \
  --source-dir ~/Projects/voice-auth \
  --dest-dir eval/audio
```
Add `--manifest-only` on the host to copy WAVs and build `manifest.csv` without Silero VAD.

### 30-Minute Soak Driver (produces input for `g0h` and `s1`)
```bash
python scripts/soak.py \
  --ws-url ws://127.0.0.1:2324/ws \
  --duration-s 1800 \
  --sample-interval-s 5 \
  --wav-dir eval/audio/utts \
  --out eval/soak-latest.json
```
Quick local smoke check without network/GPU:
```bash
python scripts/soak.py --dry-run --out /tmp/soak-dry.json
```

### Benchmark Gates (`docs/benchmarks/<gate>-<date>.{md,json}`)

- **G0h (VRAM <= 4.6 GB, RAM headroom >= 2.0 GB):**
  ```bash
  python -m scripts.bench.run g0h --input eval/soak-latest.json
  ```
- **G2h (EN WER <= 10%, TA CER <= 15%, code-mix >= 85%):**
  ```bash
  python -m scripts.bench.run g2h \
    --refs eval/audio/refs.csv \
    --transcripts eval/audio/transcripts.csv
  ```
- **G5 (premature cut-offs <= 5%, median decision <= 300 ms):**
  ```bash
  python -m scripts.bench.run g5 --input eval/turn/labels.csv
  ```
- **S1 (POC: median <= 1.8 s, p90 <= 2.8 s; `--target local`: 1.0 s / 1.5 s):**
  ```bash
  python -m scripts.bench.run s1 --input eval/soak-latest.json --target poc
  ```
- **G11 (swap parity: candidate rubric mean >= 90% of API baseline):**
  ```bash
  python -m scripts.bench.run g11 \
    --candidate eval/dialog/local_result.json \
    --baseline eval/dialog/api_result.json
  ```
