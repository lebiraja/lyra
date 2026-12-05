"""MemoryWorker: the `memory_jobs` queue and its scheduler (plan 6.7, user-model 4).

Runs extraction when the user has been idle for MEMORY_IDLE_S or the session ends, the profile after
extraction, reflection nightly or when unreflected importance passes the trigger. A job that fails 3
times is dead-lettered (E19). `MEMORY_JOBS_BRAIN=off` never calls the LLM: extraction and reflection
are not even queued, while the archive, embeddings, profile and graph sync carry on."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any

from backend.config import MemorySettings, memory_settings
from backend.db import Database
from backend.memory.extraction import ExtractionJob
from backend.memory.graph import GraphProjector
from backend.memory.index import MemoryIndex
from backend.memory.interfaces import UtilityLLM
from backend.memory.knowledge import KnowledgeStore
from backend.memory.profile import build_profile
from backend.memory.reflection import ReflectionJob

logger = logging.getLogger(__name__)

LLM_KINDS = ("extract", "reflect")
MAX_ATTEMPTS = 3
EMBED_BATCHES = 5


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class MemoryWorker:
    def __init__(
        self,
        db: Database,
        knowledge: KnowledgeStore,
        index: MemoryIndex,
        llm: UtilityLLM | None = None,
        projector: GraphProjector | None = None,
        *,
        settings: MemorySettings = memory_settings,
        purge: Callable[[], Awaitable[int]] | None = None,
        clock: Callable[[], datetime] = _utcnow,
        monotonic: Callable[[], float] = time.monotonic,
        poll_s: float = 2.0,
    ) -> None:
        self.db = db
        self.knowledge = knowledge
        self.index = index
        self.llm = llm
        self.projector = projector
        self.settings = settings
        self.purge = purge
        self.clock = clock
        self.monotonic = monotonic
        self.poll_s = poll_s
        self._last_activity = monotonic()
        self._run_lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()
        self._handlers: dict[str, Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]] = {
            "extract": self._extract, "reflect": self._reflect, "profile": self._profile,
            "embed": self._embed, "graph_sync": self._graph_sync, "purge": self._purge,
        }

    @property
    def brain_enabled(self) -> bool:
        return self.settings.MEMORY_JOBS_BRAIN != "off" and self.llm is not None

    @property
    def idle_s(self) -> float:
        return self.monotonic() - self._last_activity

    def note_activity(self) -> None:
        """Call on every user turn or mic activity: jobs wait for the idle threshold."""
        self._last_activity = self.monotonic()

    # ---- queue ----

    async def enqueue(self, kind: str, payload: dict[str, Any] | None = None, *, dedupe_key: str | None = None) -> int | None:
        if kind in LLM_KINDS and not self.brain_enabled:
            return None
        now = self.clock().isoformat()
        async with self.db.transaction() as con:
            if dedupe_key:
                cur = await con.execute(
                    "SELECT id FROM memory_jobs WHERE dedupe_key = ? AND status IN ('pending', 'running')", (dedupe_key,)
                )
                if await cur.fetchone():
                    return None
            cur = await con.execute(
                "INSERT INTO memory_jobs (kind, payload_json, dedupe_key, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (kind, json.dumps(payload or {}, ensure_ascii=False), dedupe_key, now, now),
            )
            return int(cur.lastrowid)

    async def on_session_end(self, session_id: str) -> None:
        await self.enqueue("extract", {"session_id": session_id, "trigger": "session_end"}, dedupe_key=f"extract:{session_id}")
        await self.enqueue("profile", {"trigger": "session_end"}, dedupe_key="profile")

    async def dead_jobs(self) -> list[dict[str, Any]]:
        return await self.knowledge.fetch_all("SELECT * FROM memory_jobs WHERE status = 'dead' ORDER BY id")

    async def recover(self) -> None:
        """Jobs left 'running' by a crash go back to the queue."""
        async with self.db.transaction() as con:
            await con.execute("UPDATE memory_jobs SET status = 'pending' WHERE status = 'running'")

    async def watermark(self, kind: str, session_id: str | None = None) -> int:
        sql = "SELECT MAX(json_extract(payload_json, '$.upto_id')) AS mark FROM memory_jobs WHERE kind = ? AND status = 'done'"
        params: list[Any] = [kind]
        if session_id is not None:
            sql += " AND json_extract(payload_json, '$.session_id') = ?"
            params.append(session_id)
        return int((await self.knowledge.fetch_one(sql, *params))["mark"] or 0)

    # ---- scheduling ----

    async def schedule(self) -> list[int]:
        """Queue whatever is due now. Cheap; safe to call on a timer."""
        queued: list[int | None] = []
        idle = self.idle_s >= self.settings.MEMORY_IDLE_S
        if self.brain_enabled and idle:
            for row in await self.knowledge.fetch_all(
                "SELECT session_id, MAX(id) AS last_id FROM messages WHERE deleted_at IS NULL AND role = 'user' GROUP BY session_id"
            ):
                if row["last_id"] > await self.watermark("extract", row["session_id"]):
                    queued.append(await self.enqueue(
                        "extract", {"session_id": row["session_id"], "trigger": "idle"}, dedupe_key=f"extract:{row['session_id']}"
                    ))
            if await self._reflection_due():
                queued.append(await self.enqueue("reflect", {"trigger": "nightly"}, dedupe_key="reflect"))
        if await self.index.pending_count() and self.index.embedder is not None:
            queued.append(await self.enqueue("embed", dedupe_key="embed"))
        if self.projector is not None and await self.projector.pending():
            queued.append(await self.enqueue("graph_sync", dedupe_key="graph_sync"))
        if self.purge is not None:
            rows = await self.knowledge.fetch_all("SELECT 1 FROM messages WHERE deleted_at IS NOT NULL LIMIT 1")
            if rows:
                queued.append(await self.enqueue("purge", dedupe_key="purge"))
        return [q for q in queued if q is not None]

    async def _reflection_due(self) -> bool:
        after = await self.watermark("reflect")
        reflection = ReflectionJob(self.db, self.knowledge, self.llm)  # type: ignore[arg-type]
        if await reflection.unreflected_importance(after) >= self.settings.REFLECTION_IMPORTANCE_TRIGGER:
            return True
        now = self.clock().astimezone()
        if now.hour < self.settings.REFLECTION_HOUR:
            return False
        last = await self.knowledge.fetch_all(
            "SELECT updated_at FROM memory_jobs WHERE kind = 'reflect' AND status IN ('done', 'dead') ORDER BY id DESC LIMIT 1"
        )
        if last and datetime.fromisoformat(last[0]["updated_at"]).astimezone().date() == now.date():
            return False
        row = await self.knowledge.fetch_one("SELECT 1 FROM messages WHERE id > ? AND role = 'user' AND deleted_at IS NULL LIMIT 1", after)
        return row is not None

    # ---- execution ----

    async def run_once(self) -> int:
        """Run queued jobs now (idle-gated ones wait for idleness). Returns how many ran."""
        ran = 0
        async with self._run_lock:
            while (job := await self._claim()) is not None:
                await self._execute(job)
                ran += 1
        return ran

    async def _claim(self) -> dict[str, Any] | None:
        idle = self.idle_s >= self.settings.MEMORY_IDLE_S
        async with self.db.transaction() as con:
            for job in await self.knowledge.fetch_all("SELECT * FROM memory_jobs WHERE status = 'pending' ORDER BY id"):
                payload = json.loads(job["payload_json"])
                if job["kind"] in LLM_KINDS and not self.brain_enabled:
                    continue
                if job["kind"] in LLM_KINDS and not idle and payload.get("trigger") != "session_end":
                    continue
                await con.execute(
                    "UPDATE memory_jobs SET status = 'running', attempts = attempts + 1, updated_at = ? WHERE id = ?",
                    (self.clock().isoformat(), job["id"]),
                )
                return {**job, "attempts": job["attempts"] + 1, "payload": payload}
        return None

    async def _execute(self, job: dict[str, Any]) -> None:
        try:
            result = await self._handlers[job["kind"]](job["payload"])
        except Exception as exc:
            dead = job["attempts"] >= MAX_ATTEMPTS
            logger.warning("memory job %s (%s) failed attempt %d: %s", job["id"], job["kind"], job["attempts"], exc)
            await self._finish(job["id"], "dead" if dead else "pending", job["payload"], error=f"{type(exc).__name__}: {exc}")
            return
        await self._finish(job["id"], "done", {**job["payload"], **result})

    async def _finish(self, job_id: int, status: str, payload: dict[str, Any], error: str | None = None) -> None:
        async with self.db.transaction() as con:
            await con.execute(
                "UPDATE memory_jobs SET status = ?, payload_json = ?, last_error = ?, updated_at = ? WHERE id = ?",
                (status, json.dumps(payload, ensure_ascii=False), error, self.clock().isoformat(), job_id),
            )

    # ---- handlers ----

    async def _extract(self, payload: dict[str, Any]) -> dict[str, Any]:
        session_id = payload["session_id"]
        # A re-extraction (after a transcript correction) names its own window and must not move the watermark.
        pinned = "after_id" in payload
        result = await ExtractionJob(self.db, self.knowledge, self.llm).run(  # type: ignore[arg-type]
            session_id,
            payload["after_id"] if pinned else await self.watermark("extract", session_id),
            payload.get("until_id"),
        )
        if pinned:
            result.pop("upto_id", None)
        await self.enqueue("profile", {"trigger": "after_extract"}, dedupe_key="profile")
        await self.enqueue("embed", dedupe_key="embed")
        return result

    async def _reflect(self, payload: dict[str, Any]) -> dict[str, Any]:
        result = await ReflectionJob(self.db, self.knowledge, self.llm).run(  # type: ignore[arg-type]
            await self.watermark("reflect"), self.clock()
        )
        await self.enqueue("profile", {"trigger": "after_reflect"}, dedupe_key="profile")
        return result

    async def _profile(self, payload: dict[str, Any]) -> dict[str, Any]:
        text, fact_ids = await build_profile(self.db, self.knowledge, self.settings.PROFILE_MAX_TOKENS)
        version = await self.knowledge.save_profile(text, fact_ids) if text else None
        return {"profile_version": version}

    async def _embed(self, payload: dict[str, Any]) -> dict[str, Any]:
        total = 0
        for _ in range(EMBED_BATCHES):
            done = await self.index.embed_pending()
            total += done
            if not done:
                break
        return {"embedded": total}

    async def _graph_sync(self, payload: dict[str, Any]) -> dict[str, Any]:
        return {"delivered": await self.projector.drain() if self.projector else 0}

    async def _purge(self, payload: dict[str, Any]) -> dict[str, Any]:
        return {"purged": await self.purge() if self.purge else 0}

    # ---- lifecycle ----

    def start(self) -> None:
        self._stop.clear()
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            await self._task
            self._task = None

    async def _loop(self) -> None:
        await self.recover()
        while not self._stop.is_set():
            try:
                await self.schedule()
                await self.run_once()
            except Exception:
                logger.exception("memory worker tick failed")
            try:
                await asyncio.wait_for(self._stop.wait(), self.poll_s)
            except asyncio.TimeoutError:
                pass
