"""KnowledgeStore: every write to the derived layers (L2 facts/entities/episodes/lyra_self, L3
insights/routines/style/topics/open loops, L4 profile).

Each method is one transaction that also keeps `memory_items` (for FTS/vec) and `graph_outbox`
(for Neo4j) in step, so a derived row is never searchable or projected without existing in SQLite.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Literal

import aiosqlite

from backend.db import Database
from backend.memory.index import MemoryIndex
from backend.memory.text import slug, tokenize

USER_SUBJECTS = frozenset({"user", "me", "i", ""})
PROFILE_VERSIONS_KEPT = 50
FactOutcome = Literal["inserted", "confirmed", "superseded", "closed", "ignored"]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _norm(text: str) -> str:
    return " ".join(tokenize(text)) or text.casefold().strip()


def fact_text(subject: str | None, predicate: str, obj: str) -> str:
    phrase = f"{predicate.replace('_', ' ')} {obj}".strip()
    return f"{subject} {phrase}" if subject else phrase


def merge_ids(existing: list[str], new: list[str]) -> list[str]:
    return list(dict.fromkeys([*existing, *new]))


class KnowledgeStore:
    def __init__(self, db: Database, index: MemoryIndex) -> None:
        self.db = db
        self.index = index

    # ---- plumbing ----

    async def outbox(self, op: str, entity: str, row_id: int) -> None:
        await self.db.db.execute(
            "INSERT INTO graph_outbox (op, entity, row_id, created_at) VALUES (?, ?, ?, ?)",
            (op, entity, row_id, _now()),
        )

    async def fetch_one(self, sql: str, *params: Any) -> aiosqlite.Row | None:
        cur = await self.db.db.execute(sql, params)
        return await cur.fetchone()

    async def fetch_all(self, sql: str, *params: Any) -> list[dict[str, Any]]:
        cur = await self.db.db.execute(sql, params)
        return [dict(r) for r in await cur.fetchall()]

    # ---- entities ----

    async def find_entity(self, name: str) -> dict[str, Any] | None:
        key = _norm(name)
        row = await self.fetch_one("SELECT * FROM entities WHERE name_key = ? ORDER BY id LIMIT 1", key)
        if row:
            return dict(row)
        for entity in await self.fetch_all("SELECT * FROM entities"):
            if key in (_norm(a) for a in json.loads(entity["aliases_json"])):
                return entity
        return None

    async def get_or_create_entity(self, name: str, type_: str = "thing", aliases: list[str] | None = None) -> int:
        aliases = aliases or []
        async with self.db.transaction() as con:
            existing = await self.find_entity(name)
            now = _now()
            if existing:
                merged = merge_ids(json.loads(existing["aliases_json"]), aliases)
                if merged != json.loads(existing["aliases_json"]):
                    await con.execute(
                        "UPDATE entities SET aliases_json = ?, updated_at = ? WHERE id = ?",
                        (json.dumps(merged, ensure_ascii=False), now, existing["id"]),
                    )
                    await self.outbox("upsert", "entity", existing["id"])
                return int(existing["id"])
            cur = await con.execute(
                """INSERT INTO entities (name, name_key, type, aliases_json, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (name.strip(), _norm(name), type_, json.dumps(aliases, ensure_ascii=False), now, now),
            )
            await self.outbox("upsert", "entity", cur.lastrowid)
            return int(cur.lastrowid)

    # ---- facts (plan 11.3) ----

    async def apply_fact(
        self,
        *,
        subject: str = "user",
        predicate: str,
        object: str,
        evidence: list[str],
        confidence: float = 0.6,
        canonical_key: str | None = None,
        negates: bool = False,
        valid_from: str | None = None,
        valid_to: str | None = None,
        session_id: str | None = None,
        lang: str | None = None,
        entity_type: str = "person",
    ) -> FactOutcome:
        """Insert, confirm, supersede or negate by canonical key. Every fact needs evidence turns."""
        if not evidence:
            raise ValueError("a fact needs at least one source turn")
        user_subject = subject.strip().casefold() in USER_SUBJECTS
        key = (canonical_key or f"{slug(predicate)}:{slug(subject)}:{slug(object)}").strip().lower()
        now = _now()
        async with self.db.transaction() as con:
            subject_id = None if user_subject else await self.get_or_create_entity(subject, entity_type)
            active = await self.fetch_all(
                "SELECT * FROM facts WHERE canonical_key = ? AND status = 'active' AND valid_to IS NULL ORDER BY id DESC",
                key,
            )
            closes_at = valid_to or valid_from or now
            if negates:
                for old in active:
                    await self._close_fact(con, old["id"], closes_at)
                return "closed" if active else "ignored"
            if active and _norm(active[0]["object"]) == _norm(object):
                old = active[0]
                await con.execute(
                    "UPDATE facts SET confirmations = confirmations + 1, confidence = MIN(1.0, confidence + 0.1),"
                    " evidence_json = ? WHERE id = ?",
                    (json.dumps(merge_ids(json.loads(old["evidence_json"]), evidence)), old["id"]),
                )
                await self.outbox("upsert", "fact", old["id"])
                return "confirmed"
            for old in active:
                await self._close_fact(con, old["id"], closes_at)
            object_entity = await self.find_entity(object)
            cur = await con.execute(
                """INSERT INTO facts (canonical_key, subject_id, predicate, object, object_id, confidence,
                       status, valid_from, valid_to, recorded_at, source_turn_id, evidence_json, session_id, lang)
                   VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, ?, ?)""",
                (key, subject_id, predicate, object, object_entity["id"] if object_entity else None,
                 confidence, valid_from or now, valid_to, now, evidence[0], json.dumps(evidence),
                 session_id, lang),
            )
            fact_id = int(cur.lastrowid)
            if subject_id is not None and object_entity is not None:
                await con.execute(
                    "INSERT INTO edges (src_id, dst_id, relation, fact_id, valid_from, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (subject_id, object_entity["id"], predicate, fact_id, valid_from or now, now),
                )
            label = None if user_subject else subject.strip()
            await self.index.upsert_item(
                "fact", fact_id, fact_text(label, predicate, object), lang=lang, occurred_at=valid_from or now
            )
            await self.outbox("upsert", "fact", fact_id)
            return "superseded" if active else "inserted"

    async def _close_fact(self, con: aiosqlite.Connection, fact_id: int, closes_at: str) -> None:
        await con.execute("UPDATE facts SET status = 'superseded', valid_to = ? WHERE id = ?", (closes_at, fact_id))
        await con.execute("UPDATE edges SET valid_to = ? WHERE fact_id = ?", (closes_at, fact_id))
        await self.outbox("upsert", "fact", fact_id)

    async def get_fact(self, fact_id: int) -> dict[str, Any] | None:
        row = await self.fetch_one("SELECT * FROM facts WHERE id = ?", fact_id)
        return dict(row) if row else None

    async def list_facts(
        self, *, status: str | None = "active", q: str | None = None, limit: int = 50, offset: int = 0
    ) -> list[dict[str, Any]]:
        clauses, params = [], []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if q:
            clauses.append("(object LIKE ? OR predicate LIKE ?)")
            params += [f"%{q}%", f"%{q}%"]
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        return await self.fetch_all(f"SELECT * FROM facts {where} ORDER BY id DESC LIMIT ? OFFSET ?", *params, limit, offset)

    async def edit_fact(self, fact_id: int, *, object: str | None = None, confidence: float | None = None) -> dict[str, Any] | None:
        """A user edit: wins over extraction, so confidence goes to 1 unless given."""
        fact = await self.get_fact(fact_id)
        if fact is None or fact["status"] == "deleted":
            return None
        async with self.db.transaction() as con:
            new_object = object if object is not None else fact["object"]
            await con.execute(
                "UPDATE facts SET object = ?, confidence = ? WHERE id = ?",
                (new_object, confidence if confidence is not None else (1.0 if object is not None else fact["confidence"]), fact_id),
            )
            subject = await self.fetch_one("SELECT name FROM entities WHERE id = ?", fact["subject_id"]) if fact["subject_id"] else None
            await self.index.upsert_item(
                "fact", fact_id, fact_text(subject["name"] if subject else None, fact["predicate"], new_object),
                lang=fact["lang"], occurred_at=fact["valid_from"],
            )
            await self.outbox("upsert", "fact", fact_id)
            if fact["session_id"] and await self.fetch_one("SELECT 1 FROM sessions WHERE id = ?", fact["session_id"]):
                await self.db.record_event(
                    fact["session_id"], "memory_fact_edited", metadata={"fact_id": fact_id}
                )
        return await self.get_fact(fact_id)

    async def delete_fact(self, fact_id: int) -> bool:
        """status='deleted', text redacted, derived index rows removed, graph delete queued."""
        fact = await self.get_fact(fact_id)
        if fact is None or fact["status"] == "deleted":
            return False
        async with self.db.transaction() as con:
            await con.execute(
                "UPDATE facts SET status = 'deleted', object = '', evidence_json = '[]', valid_to = COALESCE(valid_to, ?) WHERE id = ?",
                (_now(), fact_id),
            )
            await con.execute("DELETE FROM edges WHERE fact_id = ?", (fact_id,))
            await self.index.remove_item("fact", fact_id)
            await self.outbox("delete", "fact", fact_id)
        return True

    # ---- episodes, loops, lyra_self ----

    async def add_episode(
        self, *, session_id: str | None, started_at: str | None, ended_at: str | None, summary: str,
        mood: str | None, lang: str | None, people: list[str], topics: list[str], evidence: list[str],
    ) -> int:
        async with self.db.transaction() as con:
            cur = await con.execute(
                """INSERT INTO episodes (session_id, started_at, ended_at, summary, mood, lang, people_json,
                       topics_json, evidence_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (session_id, started_at, ended_at, summary, mood, lang, json.dumps(people, ensure_ascii=False),
                 json.dumps(topics, ensure_ascii=False), json.dumps(evidence)),
            )
            await self.index.upsert_item("episode", cur.lastrowid, summary, lang=lang, occurred_at=ended_at)
            await self.outbox("upsert", "episode", cur.lastrowid)
            return int(cur.lastrowid)

    async def add_open_loop(
        self, *, text: str, kind: str, due_at: str | None, entity_ids: list[int], source_turn_id: str | None
    ) -> int:
        async with self.db.transaction() as con:
            dup = await self.fetch_one(
                "SELECT id FROM open_loops WHERE text = ? AND status IN ('open', 'followed_up')", text
            )
            if dup:
                return int(dup["id"])
            cur = await con.execute(
                """INSERT INTO open_loops (text, kind, due_at, entity_ids_json, source_turn_id, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (text, kind, due_at, json.dumps(entity_ids), source_turn_id, _now()),
            )
            await self.outbox("upsert", "open_loop", cur.lastrowid)
            return int(cur.lastrowid)

    async def set_loop_status(self, loop_id: int, status: Literal["followed_up", "closed", "dropped"]) -> bool:
        async with self.db.transaction() as con:
            cur = await con.execute(
                "UPDATE open_loops SET status = ? WHERE id = ? AND status IN ('open', 'followed_up')", (status, loop_id)
            )
            if cur.rowcount:
                await self.outbox("upsert", "open_loop", loop_id)
            return cur.rowcount > 0

    async def add_lyra_self(self, *, statement: str, topic: str | None, said_at: str, turn_id: str | None) -> int:
        async with self.db.transaction() as con:
            dup = await self.fetch_one("SELECT id FROM lyra_self WHERE statement = ? AND status = 'active'", statement)
            if dup:
                return int(dup["id"])
            cur = await con.execute(
                "INSERT INTO lyra_self (statement, topic, said_at, turn_id) VALUES (?, ?, ?, ?)",
                (statement, topic, said_at, turn_id),
            )
            return int(cur.lastrowid)

    # ---- understanding layer ----

    async def upsert_insight(
        self, *, kind: str, text: str, evidence: list[str], confidence: float,
        period_from: str | None = None, period_to: str | None = None,
    ) -> int | None:
        """Same text again merges evidence and bumps the version; a dismissed insight never returns."""
        key = _norm(text)
        async with self.db.transaction() as con:
            for row in await self.fetch_all("SELECT * FROM insights WHERE status IN ('active', 'dismissed')"):
                if _norm(row["text"]) != key:
                    continue
                if row["status"] == "dismissed":
                    return None
                await con.execute(
                    "UPDATE insights SET evidence_json = ?, confidence = MAX(confidence, ?), version = version + 1 WHERE id = ?",
                    (json.dumps(merge_ids(json.loads(row["evidence_json"]), evidence)), confidence, row["id"]),
                )
                return int(row["id"])
            cur = await con.execute(
                """INSERT INTO insights (kind, text, evidence_json, confidence, period_from, period_to, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (kind, text, json.dumps(evidence), confidence, period_from, period_to, _now()),
            )
            await self.index.upsert_item("insight", cur.lastrowid, text, occurred_at=period_to or _now())
            return int(cur.lastrowid)

    async def upsert_routine(self, *, name: str, schedule: dict[str, Any], evidence: list[str], confidence: float) -> int:
        async with self.db.transaction() as con:
            for row in await self.fetch_all("SELECT * FROM routines WHERE valid_to IS NULL"):
                if _norm(row["name"]) == _norm(name):
                    await con.execute(
                        "UPDATE routines SET schedule_json = ?, evidence_json = ?, confidence = ?, updated_at = ? WHERE id = ?",
                        (json.dumps(schedule), json.dumps(merge_ids(json.loads(row["evidence_json"]), evidence)),
                         confidence, _now(), row["id"]),
                    )
                    return int(row["id"])
            now = _now()
            cur = await con.execute(
                """INSERT INTO routines (name, schedule_json, evidence_json, confidence, valid_from, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (name, json.dumps(schedule), json.dumps(evidence), confidence, now, now),
            )
            return int(cur.lastrowid)

    async def latest_style(self) -> dict[str, Any] | None:
        row = await self.fetch_one("SELECT json FROM style_profile ORDER BY version DESC LIMIT 1")
        return json.loads(row["json"]) if row else None

    async def save_style(self, style: dict[str, Any]) -> int | None:
        if style == await self.latest_style():
            return None
        async with self.db.transaction() as con:
            row = await self.fetch_one("SELECT COALESCE(MAX(version), 0) + 1 AS v FROM style_profile")
            await con.execute(
                "INSERT INTO style_profile (version, json, created_at) VALUES (?, ?, ?)",
                (row["v"], json.dumps(style, ensure_ascii=False), _now()),
            )
            return int(row["v"])

    async def upsert_topic(self, *, label: str, entity_ids: list[int], seen_at: str, turns: int = 1) -> int:
        async with self.db.transaction() as con:
            for row in await self.fetch_all("SELECT * FROM topics"):
                if _norm(row["label"]) == _norm(label):
                    await con.execute(
                        "UPDATE topics SET last_seen = ?, turn_count = turn_count + ?, entity_ids_json = ? WHERE id = ?",
                        (seen_at, turns, json.dumps(entity_ids), row["id"]),
                    )
                    return int(row["id"])
            cur = await con.execute(
                "INSERT INTO topics (label, entity_ids_json, first_seen, last_seen, turn_count) VALUES (?, ?, ?, ?, ?)",
                (label, json.dumps(entity_ids), seen_at, seen_at, turns),
            )
            return int(cur.lastrowid)

    async def bump_disclosure(self, depth: int) -> None:
        """disclosure_depth is an EMA (alpha 0.1) of the per-window values (user-model 4.4)."""
        async with self.db.transaction() as con:
            row = await self.fetch_one("SELECT disclosure_depth FROM relationship_state WHERE id = 1")
            if row is None:
                await con.execute(
                    "INSERT INTO relationship_state (id, disclosure_depth, updated_at) VALUES (1, ?, ?)", (float(depth), _now())
                )
            else:
                ema = 0.9 * row["disclosure_depth"] + 0.1 * depth
                await con.execute("UPDATE relationship_state SET disclosure_depth = ?, updated_at = ? WHERE id = 1", (ema, _now()))

    # ---- profile (L4) ----

    async def latest_profile(self) -> dict[str, Any] | None:
        row = await self.fetch_one("SELECT * FROM person_profile ORDER BY version DESC LIMIT 1")
        return dict(row) if row else None

    async def save_profile(self, text: str, source_fact_ids: list[int]) -> int | None:
        """New version only when the text changed; the last 50 versions are kept."""
        latest = await self.latest_profile()
        if latest and latest["text"] == text:
            return None
        version = (latest["version"] if latest else 0) + 1
        async with self.db.transaction() as con:
            await con.execute(
                "INSERT INTO person_profile (version, text, created_at, source_fact_ids_json) VALUES (?, ?, ?, ?)",
                (version, text, _now(), json.dumps(source_fact_ids)),
            )
            await con.execute("DELETE FROM person_profile WHERE version <= ?", (version - PROFILE_VERSIONS_KEPT,))
        return version

    async def set_importance(self, scores: dict[str, int]) -> None:
        async with self.db.transaction() as con:
            for turn_id, score in scores.items():
                await con.execute("UPDATE messages SET importance = ? WHERE turn_id = ? AND role = 'user'", (score, turn_id))
