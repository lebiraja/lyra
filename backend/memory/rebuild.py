"""Rebuild every projection from the archive (user-model 7, `make memory-rebuild`).

L0 (messages) and L1 (signals) are the source of truth. This re-derives the knowledge and
understanding layers by re-running extraction over the whole archive, and rebuilds the search
indexes and the graph. Plain callables: the integrator wires them to a CLI."""

from __future__ import annotations

import logging
from typing import Any

from backend.db import Database
from backend.memory.graph import enqueue_full_projection
from backend.memory.jobs import MemoryWorker

logger = logging.getLogger(__name__)

_L2_L4 = (
    "facts", "entities", "edges", "episodes", "lyra_self", "insights", "routines", "style_profile",
    "open_loops", "topics", "person_profile", "relationship_state", "graph_outbox",
)
MAX_PASSES = 10_000  # a runaway guard; one pass is one extraction window of 60 turns


async def reindex_archive(db: Database) -> int:
    """Make memory_items' turn rows match the archive exactly (vectors are re-embedded lazily)."""
    async with db.transaction() as con:
        await con.execute(
            "DELETE FROM memory_items WHERE kind = 'turn' AND ref_id NOT IN (SELECT id FROM messages WHERE deleted_at IS NULL)"
        )
        await con.execute(
            """UPDATE memory_items SET text = (SELECT content FROM messages WHERE messages.id = memory_items.ref_id)
               WHERE kind = 'turn'"""
        )
        cur = await con.execute(
            """INSERT INTO memory_items (kind, ref_id, text, lang, occurred_at, created_at)
               SELECT 'turn', id, content, lang, created_at, created_at FROM messages
               WHERE deleted_at IS NULL AND id NOT IN (SELECT ref_id FROM memory_items WHERE kind = 'turn')"""
        )
        return cur.rowcount


async def clear_derived(db: Database) -> None:
    async with db.transaction() as con:
        for table in _L2_L4:
            await con.execute(f"DELETE FROM {table}")
        await con.execute("DELETE FROM memory_items WHERE kind != 'turn'")
        await con.execute("DELETE FROM memory_jobs WHERE kind IN ('extract', 'reflect', 'profile')")


async def rebuild_memory(db: Database, worker: MemoryWorker, *, graph: bool = True) -> dict[str, Any]:
    """Re-derive L2-L4 and all indexes from L0 + L1. Resumable: it only queues jobs, and
    `memory_jobs` survives a restart (the worker picks them up again). Needs a brain; with
    MEMORY_JOBS_BRAIN off only the indexes, profile and graph are rebuilt and L2-L4 are kept."""
    if worker.brain_enabled:  # without a brain the derived layers cannot be re-derived, so they are kept
        await clear_derived(db)
    reindexed = await reindex_archive(db)
    async with db.transaction() as con:
        await con.execute("DELETE FROM memory_vectors")
    passes = 0
    if worker.brain_enabled:
        for _ in range(MAX_PASSES):
            marks = await _unextracted(worker)
            if not marks:
                break
            for session_id in marks:
                await worker.enqueue("extract", {"session_id": session_id, "trigger": "session_end"}, dedupe_key=f"extract:{session_id}")
            await worker.run_once()
            passes += 1
            if await _unextracted(worker) == marks:  # every job failed or was dead-lettered: stop, do not spin
                logger.error("rebuild made no progress on %s; see dead jobs", sorted(marks))
                break
        await worker.enqueue("reflect", {"trigger": "session_end"}, dedupe_key="reflect")
        await worker.run_once()
    await worker.enqueue("profile", {"trigger": "session_end"}, dedupe_key="profile")
    await worker.enqueue("embed", dedupe_key="embed")
    await worker.run_once()
    queued = await enqueue_full_projection(db) if graph else 0
    return {"turns_indexed": reindexed, "extraction_passes": passes, "graph_rows_queued": queued}


async def _unextracted(worker: MemoryWorker) -> dict[str, int]:
    """session_id -> extraction watermark, for sessions that still have turns past it."""
    rows = await worker.knowledge.fetch_all(
        "SELECT session_id, MAX(id) AS last_id FROM messages WHERE deleted_at IS NULL GROUP BY session_id"
    )
    marks = {r["session_id"]: await worker.watermark("extract", r["session_id"]) for r in rows}
    return {s: m for s, m in marks.items() if m < next(r["last_id"] for r in rows if r["session_id"] == s)}
