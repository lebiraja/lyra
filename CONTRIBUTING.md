# Contributing to Lyra

How we work on this repo. It applies to people and to AI agents (Claude Code, Antigravity workers). The technical map is [CLAUDE.md](CLAUDE.md); the current design is [docs/v4/system-design.md](docs/v4/system-design.md).

Lyra has one owner, Lebi. He decides product questions and approves the sensitive changes listed in [§7](#7-what-needs-lebis-approval).

## 1. Before you change anything

1. Read [HANDOVER.md](HANDOVER.md) (newest entry first, especially **Rules that bite**).
2. Read the top of [STATUS.md](STATUS.md) and the docs for the area you touch (index: [docs/README.md](docs/README.md)).
3. Check [BLOCKERS.md](BLOCKERS.md) in case the work waits on Lebi.
4. For structural work, find the step in the design's migration plan (`system-design.md` §19, M0–M8) and the matching box in [docs/v4/checklist.md](docs/v4/checklist.md).

## 2. Issue → branch → PR

1. **Confirm the problem in the code first.** A report is a lead, not a fact. If it isn't real, close the issue with a short note.
2. **Open an issue** (templates in `.github/ISSUE_TEMPLATE/`): what is wrong with `file:line`, why it matters, the intended fix, how it will be verified. **One concern per issue**; a second problem gets its own issue.
3. **Branch from fresh `main`**: `fix/`, `feat/`, `refactor/`, `docs/`, `chore/`, `test/` + a short slug. Never commit to `main`.
4. **Open a PR** with the template, a conventional title and `Closes #N`. Keep it small and independently green.
5. **Merge** with `gh pr merge --merge` (merge commits, no squash), after the checks in §5 pass and any approval in §7 is given.

Large planned efforts may use one long-lived branch and PR when Lebi asks for it (D-54); the PR body then lists the work by track so it can be reviewed in parts.

## 3. Commits

- Conventional commits: `feat:`, `fix:`, `docs:`, `refactor:`, `chore:`, `test:`.
- Lebi is the only author. No `Co-Authored-By`, `Claude-Session` or "Generated with" lines in commits or PRs.
- Never force-push `main`. Rewriting dates on Lebi's branches is fine when he asks (set both `GIT_AUTHOR_DATE` and `GIT_COMMITTER_DATE`).
- Never commit `.env`, `models/`, `data/`, `logs/`, or `reference/` (except its README). No secrets or personal data in commits, issues, PRs or comments.

## 4. Code

- **Python 3.12**: type hints everywhere, Pydantic models at boundaries, async/await, no blocking calls on the event loop (use executors for CPU work). Dependencies are pinned in `requirements*.txt` and installed only in Docker.
- **TypeScript**: `strict: true`, no `any`, Zod at API boundaries (generated from the Pydantic protocol), named exports.
- **Structure** follows the design (`system-design.md` §5): `domain/` code is pure and I/O-free; only the composition root builds adapters; only brain adapters may open outbound connections.
- **Protocol changes**: edit `backend/api/protocol.py`, regenerate Zod with `scripts/gen_zod.py`, update `docs/API.md`, all in the same PR.
- **Spoken output**: nothing that reaches TTS may contain markdown, emojis or lists.
- **Models**: no new resident GPU model without a VRAM line item and a measurement (6 GB limit).

## 5. Tests and verification

- Every bug fix gets a regression test that fails before and passes after. New logic gets tests; auth, data mutations and memory deletion get full coverage.
- Run tests in Docker: `make test` (fakes, no GPU). Real models: `make test-smoke`. Frontend: `npx vitest run` and `npm run build`.
- Read the output and report failures honestly; never claim green without running it.
- Baselines for comparisons: `git worktree add --detach`, never `git stash`.
- Generated files (bench reports) are restored, not committed.
- If GitHub Actions is down, run the checks locally and paste the result line into the PR.
- Live behaviour (latency, Tamil, echo, soak) is judged by the gates in `docs/v4/plan.md` §20 and `hybrid-poc.md`, not by unit tests.

## 6. Docs and logs to keep in sync

| When | Update |
|---|---|
| A feature, fix, refactor, config change, deploy step, decision or blocker | prepend an entry to `STATUS.md` |
| A real bug fix | prepend to `docs/FIXES.md` (symptom, root cause, fix with `file:line`, verification) |
| A decision, a deviation from the plan, or a mistake | append to `DECISIONS.md` (append-only, never rewrite) |
| Something waits on a person | add to `BLOCKERS.md` (who, what unblocks it, since when) and label the issue `blocked`; remove it when it unblocks |
| Any part changes | bump it in `VERSIONS.md` (SemVer) and log it under **Unreleased** |
| Services, endpoints, data flows or env vars change | `docs/architecture.md`, `docs/API.md`, `docs/docker.md`, `.env.example` |
| A doc is added, moved or removed | `docs/README.md` index |
| End of a working session | a timestamped `HANDOVER.md` entry (newest on top) with **Rules that bite** |

## 7. What needs Lebi's approval

Agents may merge routine, verified changes (tests, docs, dependency bumps, small fixes). Stop and ask Lebi for:

- database **migrations** and anything that deletes data;
- auth, device pairing, tokens, crypto or keys;
- egress rules, the brain provider, or the spend cap;
- deploys and anything outward-facing;
- product behaviour he hasn't decided (persona, initiative, privacy defaults).

## 8. Working with AI agents

- **Claude Code** plans, writes the complex parts, verifies and integrates. Project specialists: `engineer` (plans), `implementer`, `debugger`, `test-writer`, `e2e-runner`, `docs-keeper` (owns `docs/architecture.md`), `logger` (STATUS/FIXES entries), `researcher`.
- **Antigravity workers** do routine bulk work and reviews, always through `agw run` (never raw `agy -p`), each in its own git worktree. Watch with `agw dash`; redirect with `agw say`. Never delegate auth, crypto, payments, migrations, data deletion or deploys.
- Worker output is checked before it is trusted: read the diff, run the tests, spot-check claims against the code (see `docs/v4/reviews/triage.md` for an example).
- External reviews are saved unedited in `docs/v4/reviews/`, with a triage file recording what was accepted.

## 9. Third-party code

`reference/` holds shallow clones of related projects for **reading only**: don't run their scripts, don't install them, and check the licence before copying anything. Findings go to `docs/research/`.

## 10. Releases

SemVer per part (backend, frontend, protocol, persona, docs) in `VERSIONS.md`. The POC versions are `-poc.N` pre-releases; v4.0.0 ships only after the swap-back gate G11 passes.
