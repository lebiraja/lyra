"""Edit, forget and delete with propagation (user-model 7, plan 11.7, E32).

The archive is the source of truth and everything derived hangs off turn ids, so deleting a turn
removes every derived row whose only source it was, and strips its id from rows with several sources.
A delete is soft first (hidden from history, search and retrieval at once), then purged per turn in
its own transaction; a failed purge stays hidden and is retried."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Protocol

import aiosqlite

from backend.db import Database
from backend.memory.audio import AudioArchive
from backend.memory.knowledge import KnowledgeStore

logger = logging.getLogger(__name__)

# (table, memory_items kind or None, outbox entity or None, min evidence rows that keep it alive)
_EVIDENCE_TABLES = (
    ("facts", "fact", "fact", 1),
    ("episodes", "episode", "episode", 1),
    ("insights", "insight", None, 2),  # an insight needs >= 2 evidence turns (user-model 4.3)
    ("routines", None, None, 1),
)
_DERIVED_TABLES = (
    "facts", "entities", "edges", "episodes", "person_profile", "insights", "routines", "style_profile",
    "open_loops", "topics", "relationship_state", "lyra_self", "memory_jobs", "graph_outbox",
    "memory_artifacts", "memories",
)
_CONVERSATION_TABLES = (
    "turn_signals", "observations", "audio_clips", "perception_minutes", "initiative_ledger",
    "conversation_events", "messages", "sessions",
)


class JobQueue(Protocol):
    brain_enabled: bool

    async def enqueue(self, kind: str, payload: dict[str, Any] | None = None, *, dedupe_key: str | None = None) -> int | None: ...


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class MemoryAdmin:
    def __init__(
        self, db: Database, knowledge: KnowledgeStore, audio: AudioArchive | None = None, jobs: JobQueue | None = None
    ) -> None:
        self.db = db
        self.knowledge = knowledge
        self.audio = audio
        self.jobs = jobs

    # ---- derived-row propagation ----

    async def _strip_turn(self, con: aiosqlite.Connection, turn_id: str) -> dict[str, int]:
        """Remove `turn_id` from every derived row; rows left without enough evidence are deleted."""
        counts = {"deleted": 0, "trimmed": 0}
        for table, kind, entity, keep_min in _EVIDENCE_TABLES:
            cur = await con.execute(
                f"SELECT id, evidence_json FROM {table} WHERE EXISTS "
                f"(SELECT 1 FROM json_each({table}.evidence_json) WHERE value = ?)",
                (turn_id,),
            )
            for row in await cur.fetchall():
                remaining = [t for t in json.loads(row["evidence_json"]) if t != turn_id]
                if len(remaining) < keep_min:
                    await con.execute(f"DELETE FROM {table} WHERE id = ?", (row["id"],))
                    if kind:
                        await self.knowledge.index.remove_item(kind, row["id"])
                    if entity:
                        await self.knowledge.outbox("delete", entity, row["id"])
                    counts["deleted"] += 1
                else:
                    extra = ", source_turn_id = ?" if table == "facts" else ""
                    params = [json.dumps(remaining), *([remaining[0]] if extra else []), row["id"]]
                    await con.execute(f"UPDATE {table} SET evidence_json = ?{extra} WHERE id = ?", params)
                    counts["trimmed"] += 1
        cur = await con.execute("SELECT id FROM open_loops WHERE source_turn_id = ?", (turn_id,))
        for row in await cur.fetchall():
            await con.execute("DELETE FROM open_loops WHERE id = ?", (row["id"],))
            await self.knowledge.outbox("delete", "open_loop", row["id"])
            counts["deleted"] += 1
        cur = await con.execute("DELETE FROM lyra_self WHERE turn_id = ?", (turn_id,))
        counts["deleted"] += cur.rowcount
        return counts

    # ---- turns ----

    async def delete_turn(self, turn_id: str, *, purge: bool = True) -> Literal["missing", "purged", "pending_purge"]:
        async with self.db.transaction() as con:
            cur = await con.execute("SELECT id FROM messages WHERE turn_id = ?", (turn_id,))
            ids = [r["id"] for r in await cur.fetchall()]
            if not ids:
                return "missing"
            marks = ",".join("?" * len(ids))
            await con.execute(f"UPDATE messages SET deleted_at = COALESCE(deleted_at, ?) WHERE id IN ({marks})", (_now(), *ids))
            # unsearchable immediately: the index rows go now, the rest at purge
            await con.execute(f"DELETE FROM memory_items WHERE kind = 'turn' AND ref_id IN ({marks})", ids)
        if purge and await self.purge_turn(turn_id):
            return "purged"
        return "pending_purge"

    async def purge_turn(self, turn_id: str) -> bool:
        """Hard-delete one soft-deleted turn and everything derived only from it. False on failure (E32)."""
        try:
            async with self.db.transaction() as con:
                cur = await con.execute(
                    "SELECT id FROM messages WHERE turn_id = ? AND deleted_at IS NOT NULL", (turn_id,)
                )
                ids = [r["id"] for r in await cur.fetchall()]
                if not ids:
                    return True
                await self._strip_turn(con, turn_id)
                await con.execute("DELETE FROM turn_signals WHERE turn_id = ?", (turn_id,))
                marks = ",".join("?" * len(ids))
                await con.execute(f"DELETE FROM memory_items WHERE kind = 'turn' AND ref_id IN ({marks})", ids)
                await con.execute(f"DELETE FROM messages WHERE id IN ({marks})", ids)
            if self.audio is not None:
                await self.audio.delete(self.db, turn_id)
            return True
        except Exception:
            logger.warning("purge of turn %s failed; it stays hidden and is retried", turn_id, exc_info=True)
            return False

    async def purge_deleted(self) -> int:
        """Retry every pending purge (the worker calls this about every 60 s). Returns turns purged."""
        cur = await self.db.db.execute("SELECT DISTINCT turn_id FROM messages WHERE deleted_at IS NOT NULL")
        purged = 0
        for row in await cur.fetchall():
            purged += await self.purge_turn(row["turn_id"])
        return purged

    async def forget_last_turn(self) -> str | None:
        """Voice 'forget that': the last user turn and everything learnt from it."""
        cur = await self.db.db.execute(
            "SELECT turn_id FROM messages WHERE role = 'user' AND deleted_at IS NULL ORDER BY id DESC LIMIT 1"
        )
        row = await cur.fetchone()
        if row is None:
            return None
        await self.delete_turn(row["turn_id"])
        return row["turn_id"]

    async def correct_turn(self, turn_id: str, text: str, role: Literal["user", "assistant"] = "user") -> dict[str, Any] | None:
        """Fix a transcript: the row is edited, what was derived from the old text is dropped, and the
        turn is queued for re-extraction when a brain is available."""
        async with self.db.transaction() as con:
            cur = await con.execute(
                "SELECT id, session_id FROM messages WHERE turn_id = ? AND role = ? AND deleted_at IS NULL", (turn_id, role)
            )
            row = await cur.fetchone()
            if row is None:
                return None
            await con.execute("UPDATE messages SET content = ?, edited_at = ? WHERE id = ?", (text, _now(), row["id"]))
            await self._strip_turn(con, turn_id)
            cur = await con.execute("SELECT MIN(id) AS lo, MAX(id) AS hi FROM messages WHERE turn_id = ?", (turn_id,))
            bounds = await cur.fetchone()
        if self.jobs is not None and self.jobs.brain_enabled:
            await self.jobs.enqueue(
                "extract",
                {"session_id": row["session_id"], "after_id": bounds["lo"] - 1, "until_id": bounds["hi"], "trigger": "session_end"},
                dedupe_key=f"reextract:{turn_id}",
            )
        return await self.get_turn(turn_id)

    async def get_turn(self, turn_id: str) -> dict[str, Any] | None:
        fetch = self.knowledge.fetch_all
        messages = await fetch("SELECT * FROM messages WHERE turn_id = ? AND deleted_at IS NULL ORDER BY id", turn_id)
        if not messages:
            return None
        signals = await fetch("SELECT * FROM turn_signals WHERE turn_id = ?", turn_id)
        low, high = min(m["created_at"] for m in messages), max(m["created_at"] for m in messages)
        observations = await fetch(
            "SELECT * FROM observations WHERE session_id = ? AND at >= ? AND at <= ? ORDER BY at",
            messages[0]["session_id"], _shift(low, -30), _shift(high, 30),
        )
        derived = {
            "facts": await fetch(
                "SELECT id, predicate, object, status FROM facts WHERE EXISTS "
                "(SELECT 1 FROM json_each(facts.evidence_json) WHERE value = ?)", turn_id),
            "episodes": await fetch(
                "SELECT id, summary FROM episodes WHERE EXISTS (SELECT 1 FROM json_each(episodes.evidence_json) WHERE value = ?)", turn_id),
            "insights": await fetch(
                "SELECT id, kind, text FROM insights WHERE EXISTS (SELECT 1 FROM json_each(insights.evidence_json) WHERE value = ?)", turn_id),
            "open_loops": await fetch("SELECT id, text, status FROM open_loops WHERE source_turn_id = ?", turn_id),
            "lyra_self": await fetch("SELECT id, statement FROM lyra_self WHERE turn_id = ?", turn_id),
        }
        return {"turn_id": turn_id, "messages": messages, "signals": signals[0] if signals else None,
                "observations": observations, "derived": derived}

    # ---- forget ----

    async def forget_person(self, entity_id: int) -> dict[str, int] | None:
        """Delete the entity, its edges and facts and open loops; redact the name from insights and episodes."""
        entity = await self.knowledge.fetch_one("SELECT * FROM entities WHERE id = ?", entity_id)
        if entity is None:
            return None
        names = [entity["name"], *json.loads(entity["aliases_json"])]
        pattern = re.compile("|".join(re.escape(n) for n in names), re.IGNORECASE)
        counts = {"facts": 0, "open_loops": 0, "redacted": 0}
        async with self.db.transaction() as con:
            cur = await con.execute("SELECT id FROM facts WHERE subject_id = ? OR object_id = ?", (entity_id, entity_id))
            for row in await cur.fetchall():
                await con.execute("DELETE FROM facts WHERE id = ?", (row["id"],))
                await self.knowledge.index.remove_item("fact", row["id"])
                await self.knowledge.outbox("delete", "fact", row["id"])
                counts["facts"] += 1
            cur = await con.execute("SELECT id, entity_ids_json FROM open_loops")
            for row in await cur.fetchall():
                if entity_id in json.loads(row["entity_ids_json"]):
                    await con.execute("DELETE FROM open_loops WHERE id = ?", (row["id"],))
                    await self.knowledge.outbox("delete", "open_loop", row["id"])
                    counts["open_loops"] += 1
            cur = await con.execute("SELECT id, text FROM insights WHERE status != 'dismissed'")
            for row in await cur.fetchall():
                if pattern.search(row["text"]):
                    redacted = pattern.sub("someone", row["text"])
                    await con.execute("UPDATE insights SET text = ? WHERE id = ?", (redacted, row["id"]))
                    await self.knowledge.index.upsert_item("insight", row["id"], redacted)
                    counts["redacted"] += 1
            cur = await con.execute("SELECT id, summary, people_json, lang, ended_at FROM episodes")
            for row in await cur.fetchall():
                people = [p for p in json.loads(row["people_json"]) if not pattern.fullmatch(p)]
                if pattern.search(row["summary"]) or len(people) != len(json.loads(row["people_json"])):
                    redacted = pattern.sub("someone", row["summary"])
                    await con.execute("UPDATE episodes SET summary = ?, people_json = ? WHERE id = ?",
                                      (redacted, json.dumps(people, ensure_ascii=False), row["id"]))
                    await self.knowledge.index.upsert_item("episode", row["id"], redacted, lang=row["lang"], occurred_at=row["ended_at"])
                    counts["redacted"] += 1
            cur = await con.execute("SELECT id, entity_ids_json FROM topics")
            for row in await cur.fetchall():
                ids = json.loads(row["entity_ids_json"])
                if entity_id in ids:
                    await con.execute("UPDATE topics SET entity_ids_json = ? WHERE id = ?",
                                      (json.dumps([i for i in ids if i != entity_id]), row["id"]))
            await con.execute("DELETE FROM entities WHERE id = ?", (entity_id,))  # edges cascade
            await self.knowledge.outbox("delete", "entity", entity_id)
        return counts

    async def forget_all(self, *, include_conversations: bool = False) -> None:
        """Truncate what Lyra learnt (L2-L4, indexes, graph). With `include_conversations` also the archive,
        signals and audio. Only `schema_version` always survives."""
        async with self.db.transaction() as con:
            for table in _DERIVED_TABLES:
                await con.execute(f"DELETE FROM {table}")
            if include_conversations:
                for table in _CONVERSATION_TABLES:
                    await con.execute(f"DELETE FROM {table}")
                await con.execute("DELETE FROM memory_items")
            else:
                await con.execute("DELETE FROM memory_items WHERE kind != 'turn'")
            await con.execute(
                "INSERT INTO graph_outbox (op, entity, row_id, created_at) VALUES ('wipe', 'all', 0, ?)", (_now(),)
            )
        if include_conversations and self.audio is not None:
            await self.audio.wipe()


def _shift(iso: str, seconds: int) -> str:
    return (datetime.fromisoformat(iso) + timedelta(seconds=seconds)).isoformat()
