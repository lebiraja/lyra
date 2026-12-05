"""Keeps `memory_items` (and through triggers, fts_memory) in step with the knowledge tables,
and embeds items lazily. All of it is derived data: `rebuild` can recreate it from the archive."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

from backend.db import Database
from backend.memory.vectors import Embedder, VectorStore

logger = logging.getLogger(__name__)


class MemoryIndex:
    def __init__(self, db: Database, embedder: Embedder | None, vectors: VectorStore | None) -> None:
        self.db = db
        self.embedder = embedder
        self.vectors = vectors
        self._embed_retry_at = 0.0

    async def upsert_item(
        self, kind: str, ref_id: int, text: str, *, lang: str | None = None, occurred_at: str | None = None
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        async with self.db.transaction() as con:
            await con.execute(
                """INSERT INTO memory_items (kind, ref_id, text, lang, occurred_at, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(kind, ref_id) DO UPDATE SET
                       text = excluded.text, lang = excluded.lang, occurred_at = excluded.occurred_at""",
                (kind, ref_id, text, lang, occurred_at or now, now),
            )

    async def remove_item(self, kind: str, ref_id: int) -> None:
        async with self.db.transaction() as con:
            await con.execute("DELETE FROM memory_items WHERE kind = ? AND ref_id = ?", (kind, ref_id))

    async def embed_pending(self, limit: int = 64) -> int:
        """Embed items that have no vector yet. Returns how many were stored; 0 if the embedder fails (E20)."""
        if self.embedder is None or self.vectors is None:
            return 0
        cur = await self.db.db.execute(
            """SELECT mi.id, mi.text FROM memory_items mi
               LEFT JOIN memory_vectors v ON v.item_id = mi.id
               WHERE v.item_id IS NULL AND mi.kind != 'pattern'
                 AND (mi.kind != 'turn' OR EXISTS (
                     SELECT 1 FROM messages m WHERE m.id = mi.ref_id AND m.deleted_at IS NULL))
               ORDER BY mi.id LIMIT ?""",
            (limit,),
        )
        rows = await cur.fetchall()
        if not rows:
            return 0
        if time.monotonic() < self._embed_retry_at:
            return 0
        try:
            matrix = await self.embedder.embed([r["text"] for r in rows])
        except Exception as e:
            # Back off for 5 minutes instead of retrying (and logging a traceback) every idle tick.
            self._embed_retry_at = time.monotonic() + 300.0
            logger.warning("embedder failed (%s: %s); retrieval stays lexical, retrying in 5 min", type(e).__name__, e)
            return 0
        for row, vector in zip(rows, matrix):
            await self.vectors.upsert(int(row["id"]), vector, self.embedder.model)
        return len(rows)

    async def pending_count(self) -> int:
        cur = await self.db.db.execute(
            "SELECT COUNT(*) FROM memory_items mi LEFT JOIN memory_vectors v ON v.item_id = mi.id "
            "WHERE v.item_id IS NULL AND mi.kind != 'pattern'"
        )
        return int((await cur.fetchone())[0])
