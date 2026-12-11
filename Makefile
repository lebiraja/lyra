.PHONY: models up down build logs up-v4 down-v4 logs-v4 test test-smoke lint dev clean preflight progress

# One-time model download into ./models/ (Kokoro, Piper Tamil, Silero; LOCAL_BRAIN=1 adds the ~2.5 GB GGUF).
# Whisper, emotion and embedding models auto-download on first backend start.
models:
	bash scripts/download_models.sh

up:
	docker compose up -d --build

down:
	docker compose down

build:
	docker compose build

logs:
	docker compose logs -f --tail=100

# v4 hybrid POC: backend + frontend only (API brain, everything else local)
V4 := docker compose -f docker-compose.v4.yml

up-v4:
	$(V4) up -d --build

down-v4:
	$(V4) down

logs-v4:
	$(V4) logs -f --tail=100

# Unit + protocol tests (fake engines, fast). Source is bind-mounted so no rebuild is needed after edits.
test:
	docker compose -f docker-compose.v4.yml run --rm --no-deps -v ./backend:/app/backend -v ./tests:/app/tests -v ./scripts:/app/scripts:ro -v ./config:/app/config:ro backend pytest -q

# Smoke tests against real ONNX models (needs `make models` first)
test-smoke:
	docker compose -f docker-compose.v4.yml run --rm --no-deps -v ./backend:/app/backend -v ./tests:/app/tests -v ./scripts:/app/scripts:ro -v ./config:/app/config:ro backend pytest -q -m smoke

# Pyflakes (ruff) on backend + tests; TypeScript strict check on the frontend
lint:
	uvx ruff@0.14.0 check backend tests
	cd frontend && npx tsc --noEmit

# Refuse to start when another process holds the GPU (FORCE=1 overrides; Profile H needs ~4.7 GB free)
preflight:
	bash scripts/preflight.sh

# Regenerate PROGRESS.md from the GitHub milestones (host-side, needs gh)
progress:
	python3 scripts/progress.py

# Frontend dev server (vite) against a running backend
dev:
	cd frontend && npm run dev

# Removes containers AND volumes (SQLite db, Whisper cache) — destructive
clean:
	docker compose down -v --remove-orphans
