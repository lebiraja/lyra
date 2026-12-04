"""Neo4j projection through `graph_outbox` (plan 11.6). SQLite is the source of truth.

At-least-once delivery: rows are replayed in order until one fails, then the drain stops and the
outbox accumulates (E21). Every statement is a MERGE keyed by the SQLite id, so a replay is harmless.
Each row is read fresh at delivery time, so a late replay can never resurrect something deleted since."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

from backend.db import Database
from backend.memory.interfaces import GraphWriter

logger = logging.getLogger(__name__)

_ENTITY = "MERGE (e:Entity {id: $node_id}) SET e.name = $name, e.type = $type, e.aliases = $aliases"
_FACT = """
MERGE (p:Person {id: $subject_ref})
MERGE (o:Entity {id: $object_ref}) SET o.name = coalesce(o.name, $object_name)
MERGE (p)-[r:FACT {fact_id: $fact_id}]->(o)
SET r.predicate = $predicate, r.valid_from = $valid_from, r.valid_to = $valid_to,
    r.status = $status, r.confidence = $confidence
"""
_EPISODE = "MERGE (e:Episode {id: $row_id}) SET e.summary = $summary, e.ended_at = $ended_at"
_LOOP = "MERGE (l:OpenLoop {id: $row_id}) SET l.text = $text, l.status = $status, l.due_at = $due_at"
_DELETE = {
    "fact": "MATCH ()-[r:FACT {fact_id: $row_id}]->() DELETE r",
    "entity": "MATCH (e:Entity {id: $node_id}) DETACH DELETE e",
    "episode": "MATCH (e:Episode {id: $row_id}) DETACH DELETE e",
    "open_loop": "MATCH (l:OpenLoop {id: $row_id}) DETACH DELETE l",
}
WIPE = "MATCH (n) DETACH DELETE n"


class Neo4jGraphWriter:
    """GraphWriter over the neo4j async driver (imported by the caller, never here)."""

    def __init__(self, driver: Any, database: str = "neo4j") -> None:
        self.driver = driver
        self.database = database

    async def run(self, cypher: str, params: dict[str, Any]) -> None:
        async with self.driver.session(database=self.database) as session:
            await session.run(cypher, **params)


def _entity_ref(entity_id: int | None) -> str:
    return "user" if entity_id is None else f"e{entity_id}"


class GraphProjector:
    def __init__(self, db: Database, writer: GraphWriter) -> None:
        self.db = db
        self.writer = writer

    async def pending(self) -> int:
        cur = await self.db.db.execute("SELECT COUNT(*) FROM graph_outbox WHERE done_at IS NULL")
        return int((await cur.fetchone())[0])

    async def drain(self, limit: int = 200) -> int:
        """Deliver pending rows in order; stops at the first failure. Returns how many were delivered."""
        cur = await self.db.db.execute(
            "SELECT * FROM graph_outbox WHERE done_at IS NULL ORDER BY id LIMIT ?", (limit,)
        )
        delivered = 0
        for row in await cur.fetchall():
            try:
                for cypher, params in await self._statements(row["op"], row["entity"], row["row_id"]):
                    await self.writer.run(cypher, params)
            except Exception as exc:
                logger.warning("graph outbox row %s not delivered: %s", row["id"], exc)
                async with self.db.transaction() as con:
                    await con.execute("UPDATE graph_outbox SET attempts = attempts + 1 WHERE id = ?", (row["id"],))
                return delivered
            async with self.db.transaction() as con:
                await con.execute(
                    "UPDATE graph_outbox SET done_at = ? WHERE id = ?", (datetime.now(timezone.utc).isoformat(), row["id"])
                )
            delivered += 1
        return delivered

    async def _row(self, table: str, row_id: int) -> dict[str, Any] | None:
        cur = await self.db.db.execute(f"SELECT * FROM {table} WHERE id = ?", (row_id,))
        row = await cur.fetchone()
        return dict(row) if row else None

    async def _statements(self, op: str, entity: str, row_id: int) -> list[tuple[str, dict[str, Any]]]:
        if op == "wipe":
            return [(WIPE, {})]
        table = {"fact": "facts", "entity": "entities", "episode": "episodes", "open_loop": "open_loops"}[entity]
        row = await self._row(table, row_id)
        gone = row is None or op == "delete" or row.get("status") == "deleted"
        if gone:
            return [(_DELETE[entity], {"row_id": row_id, "node_id": f"e{row_id}"})]
        assert row is not None
        if entity == "entity":
            return [(_ENTITY, {"node_id": f"e{row_id}", "name": row["name"], "type": row["type"],
                               "aliases": json.loads(row["aliases_json"])})]
        if entity == "episode":
            return [(_EPISODE, {"row_id": row_id, "summary": row["summary"], "ended_at": row["ended_at"]})]
        if entity == "open_loop":
            return [(_LOOP, {"row_id": row_id, "text": row["text"], "status": row["status"], "due_at": row["due_at"]})]
        return [(_FACT, {
            "fact_id": row_id, "subject_ref": _entity_ref(row["subject_id"]),
            "object_ref": f"e{row['object_id']}" if row["object_id"] else f"lit{row_id}",
            "object_name": row["object"], "predicate": row["predicate"], "valid_from": row["valid_from"],
            "valid_to": row["valid_to"], "status": row["status"], "confidence": row["confidence"],
        })]


async def enqueue_full_projection(db: Database) -> int:
    """`make graph-rebuild`: wipe the graph, then replay every row. Returns outbox rows queued."""
    queued = 0
    async with db.transaction() as con:
        await con.execute("DELETE FROM graph_outbox")
        await con.execute("INSERT INTO graph_outbox (op, entity, row_id, created_at) VALUES ('wipe', 'all', 0, ?)",
                          (datetime.now(timezone.utc).isoformat(),))
        queued += 1
        for entity, table, where in (
            ("entity", "entities", "1"), ("fact", "facts", "status != 'deleted'"),
            ("episode", "episodes", "1"), ("open_loop", "open_loops", "status IN ('open', 'followed_up')"),
        ):
            cur = await con.execute(
                f"INSERT INTO graph_outbox (op, entity, row_id, created_at) "
                f"SELECT 'upsert', '{entity}', id, ? FROM {table} WHERE {where} ORDER BY id",
                (datetime.now(timezone.utc).isoformat(),),
            )
            queued += cur.rowcount
    return queued
