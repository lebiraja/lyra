<!-- Title: conventional commit style, e.g. "fix: resume speech after a false interruption" -->

Closes #

## What and why
<!-- One concern. What changes, and why it is needed. Link the design section or decision (D-xx) if relevant. -->

## How it was verified
<!-- Commands run and their result lines (e.g. `make test`: 474 passed). Live checks if behaviour changed. -->

## Checklist
- [ ] Tests added or updated (bug fixes: a regression test that failed before)
- [ ] `make test` green (and `npx vitest run` / `npm run build` if the frontend changed)
- [ ] Docs in sync: `docs/architecture.md`, `docs/API.md`, `docs/docker.md`, `.env.example`, `docs/README.md` index
- [ ] `STATUS.md` entry; `docs/FIXES.md` for bug fixes; `DECISIONS.md` for decisions or deviations; `VERSIONS.md` bump
- [ ] Protocol change? `protocol.py` + regenerated Zod + `docs/API.md` together
- [ ] No secrets, `.env`, `models/`, `data/` or `logs/` in the diff

## Needs Lebi's approval?
<!-- Migrations, data deletion, auth/pairing/tokens, egress rules, brain provider or spend cap, deploys. Otherwise: "No". -->
