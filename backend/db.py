"""SQLite persistence for sessions, events, and transitional memory artifacts.

The schema lives in `backend/migrations/` and is applied by `backend.memory.migrate`."""

import asyncio
import functools
import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import aiosqlite

from backend.memory.migrate import migrate


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


_MESSAGE_FIELDS = (
    "turn_id", "lang", "lang_ratio", "input_mode", "started_at", "ended_at",
    "spoken_text", "interrupted", "route", "importance",
)


async def insert_message(
    con: aiosqlite.Connection,
    session_id: str,
    role: str,
    content: str,
    meta: dict[str, Any],
) -> int:
    """Write one archive row; the same (turn_id, role) again updates it in place (idempotent)."""
    values = {name: meta.get(name) for name in _MESSAGE_FIELDS}
    values["turn_id"] = values["turn_id"] or uuid.uuid4().hex
    values["interrupted"] = int(bool(values["interrupted"]))
    cur = await con.execute(
        f"""INSERT INTO messages (session_id, role, content, created_at, {", ".join(_MESSAGE_FIELDS)})
            VALUES (?, ?, ?, ?, {", ".join("?" * len(_MESSAGE_FIELDS))})
            ON CONFLICT(turn_id, role) DO UPDATE SET
                content = excluded.content,
                spoken_text = excluded.spoken_text,
                interrupted = excluded.interrupted,
                ended_at = COALESCE(excluded.ended_at, ended_at),
                route = COALESCE(excluded.route, route),
                lang = COALESCE(excluded.lang, lang)
            RETURNING id""",
        (session_id, role, content, meta.get("created_at") or _now(), *values.values()),
    )
    row = await cur.fetchone()
    return int(row[0])


async def insert_event(
    con: aiosqlite.Connection,
    session_id: str,
    event_type: str,
    role: str | None,
    content: str | None,
    payload: dict[str, Any],
) -> int:
    created_at = payload.get("created_at", _now())
    cur = await con.execute(
        """INSERT INTO conversation_events
           (
               session_id,
               event_type,
               role,
               content,
               message_type,
               language,
               emotion_label,
               emotion_confidence,
               metadata_json,
               created_at
           )
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            session_id,
            event_type,
            role,
            content,
            payload.get("message_type"),
            payload.get("language"),
            payload.get("emotion_label"),
            payload.get("emotion_confidence"),
            json.dumps(payload, ensure_ascii=True) if payload else None,
            created_at,
        ),
    )
    return int(cur.lastrowid)


class _TxLock:
    """Re-entrant per task, so a method holding it can call another that takes it."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._owner: asyncio.Task[Any] | None = None
        self.depth = 0

    async def __aenter__(self) -> None:
        task = asyncio.current_task()
        if self._owner is task:
            self.depth += 1
            return
        await self._lock.acquire()
        self._owner, self.depth = task, 1

    async def __aexit__(self, *exc: object) -> None:
        self.depth -= 1
        if self.depth == 0:
            self._owner = None
            self._lock.release()


def _serialized(fn: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
    """Run a writer under the transaction lock so it never commits half of someone's transaction."""

    @functools.wraps(fn)
    async def wrapper(self: "Database", *args: Any, **kwargs: Any) -> Any:
        async with self._tx:
            return await fn(self, *args, **kwargs)

    return wrapper


class Database:
    def __init__(self, path: Path):
        self.path = path
        self._db: aiosqlite.Connection | None = None
        self._tx = _TxLock()

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[aiosqlite.Connection]:
        """One atomic unit: commit on success, roll back on any error or cancellation.
        Called inside another transaction of the same task, it joins that one."""
        async with self._tx:
            if self._tx.depth > 1:
                yield self.db
                return
            await self.db.execute("BEGIN IMMEDIATE")
            try:
                yield self.db
            except BaseException:
                await self.db.rollback()
                raise
            await self.db.commit()

    async def connect(self) -> None:
        await asyncio.to_thread(migrate, self.path)
        self._db = await aiosqlite.connect(self.path)
        self._db.row_factory = aiosqlite.Row
        await self._db.execute("PRAGMA foreign_keys = ON")

    @_serialized
    async def record_event(
        self,
        session_id: str,
        event_type: str,
        *,
        role: str | None = None,
        content: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> int:
        event_id = await insert_event(self.db, session_id, event_type, role, content, metadata or {})
        await self.db.commit()
        return event_id

    async def close(self) -> None:
        if self._db:
            await self._db.close()
            self._db = None

    @property
    def db(self) -> aiosqlite.Connection:
        assert self._db is not None, "Database not connected"
        return self._db

    @_serialized
    async def create_session(self, persona: str = "lyra") -> str:
        session_id = str(uuid.uuid4())
        await self.db.execute(
            "INSERT INTO sessions (id, persona, created_at) VALUES (?, ?, ?)",
            (session_id, persona, _now()),
        )
        await self.db.commit()
        return session_id

    async def session_exists(self, session_id: str) -> bool:
        cur = await self.db.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,))
        return await cur.fetchone() is not None

    async def get_session_persona(self, session_id: str) -> str | None:
        cur = await self.db.execute(
            "SELECT persona FROM sessions WHERE id = ?", (session_id,)
        )
        row = await cur.fetchone()
        return row["persona"] if row else None

    async def list_sessions(self) -> list[dict[str, Any]]:
        cur = await self.db.execute(
            """SELECT s.id, s.title, s.persona, s.created_at, COUNT(m.id) AS message_count
               FROM sessions s LEFT JOIN messages m ON m.session_id = s.id AND m.deleted_at IS NULL
               GROUP BY s.id ORDER BY s.created_at DESC"""
        )
        return [dict(r) for r in await cur.fetchall()]

    @_serialized
    async def delete_session(self, session_id: str) -> bool:
        cur = await self.db.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
        await self.db.commit()
        return cur.rowcount > 0

    @_serialized
    async def add_message(
        self,
        session_id: str,
        role: str,
        content: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        payload = metadata or {}
        created_at = payload.get("created_at", _now())
        await insert_message(
            self.db, session_id, role, content, {**payload, "created_at": created_at}
        )
        await self.record_event(
            session_id,
            "message",
            role=role,
            content=content,
            metadata={
                **payload,
                "message_type": payload.get("message_type", "final"),
                "created_at": created_at,
            },
        )
        # First user message becomes the session title
        if role == "user":
            await self.db.execute(
                """UPDATE sessions SET title = ?
                   WHERE id = ? AND title = 'New conversation'""",
                (content[:60], session_id),
            )
        await self.db.commit()

    async def get_messages(self, session_id: str) -> list[dict[str, Any]]:
        cur = await self.db.execute(
            "SELECT role, content, created_at FROM messages WHERE session_id = ? AND deleted_at IS NULL ORDER BY id",
            (session_id,),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def get_events(self, session_id: str) -> list[dict[str, Any]]:
        cur = await self.db.execute(
            """SELECT
                   id,
                   event_type,
                   role,
                   content,
                   message_type,
                   language,
                   emotion_label,
                   emotion_confidence,
                   metadata_json,
                   created_at
               FROM conversation_events
               WHERE session_id = ?
               ORDER BY id""",
            (session_id,),
        )
        events = []
        for row in await cur.fetchall():
            event = dict(row)
            raw_metadata = event.pop("metadata_json", None)
            event["metadata"] = json.loads(raw_metadata) if raw_metadata else {}
            events.append(event)
        return events

    @_serialized
    async def save_memory_artifact(
        self,
        *,
        session_id: str,
        artifact_type: str,
        content: str,
        canonical_key: str | None = None,
        confidence: float = 0.5,
        provenance_event_id: int | None = None,
        metadata: dict[str, Any] | None = None,
        valid_from: str | None = None,
        valid_to: str | None = None,
        status: str = "active",
    ) -> int:
        now = _now()
        cur = await self.db.execute(
            """INSERT INTO memory_artifacts
               (
                   session_id,
                   artifact_type,
                   content,
                   canonical_key,
                   confidence,
                   provenance_event_id,
                   metadata_json,
                   valid_from,
                   valid_to,
                   status,
                   created_at,
                   updated_at
               )
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                session_id,
                artifact_type,
                content,
                canonical_key,
                confidence,
                provenance_event_id,
                json.dumps(metadata or {}, ensure_ascii=True),
                valid_from or now,
                valid_to,
                status,
                now,
                now,
            ),
        )
        artifact_id = int(cur.lastrowid)
        await self.db.commit()
        return artifact_id

    async def list_memory_artifacts(
        self,
        *,
        session_id: str | None = None,
        artifact_type: str | None = None,
        only_active: bool = False,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if session_id is not None:
            clauses.append("session_id = ?")
            params.append(session_id)
        if artifact_type is not None:
            clauses.append("artifact_type = ?")
            params.append(artifact_type)
        if only_active:
            clauses.append("status = 'active' AND valid_to IS NULL")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        cur = await self.db.execute(
            f"""SELECT *
                FROM memory_artifacts
                {where}
                ORDER BY id DESC
                LIMIT ?""",
            (*params, limit),
        )
        artifacts = []
        for row in await cur.fetchall():
            artifact = dict(row)
            raw_metadata = artifact.pop("metadata_json", None)
            artifact["metadata"] = json.loads(raw_metadata) if raw_metadata else {}
            artifacts.append(artifact)
        return artifacts

    @_serialized
    async def invalidate_memory_artifacts(
        self,
        *,
        canonical_key: str,
        replacement_artifact_id: int | None = None,
        invalidated_at: str | None = None,
        exclude_artifact_id: int | None = None,
    ) -> None:
        now = invalidated_at or _now()
        metadata = {}
        if replacement_artifact_id is not None:
            metadata["replacement_artifact_id"] = replacement_artifact_id
        exclude_clause = ""
        params: list[Any] = [
            now,
            now,
            json.dumps(metadata, ensure_ascii=True) if metadata else "{}",
            replacement_artifact_id,
            canonical_key,
        ]
        if exclude_artifact_id is not None:
            exclude_clause = " AND id != ?"
            params.append(exclude_artifact_id)
        await self.db.execute(
            """UPDATE memory_artifacts
               SET valid_to = ?,
                   status = 'superseded',
                   updated_at = ?,
                   metadata_json = CASE
                       WHEN metadata_json IS NULL OR metadata_json = ''
                           THEN ?
                       ELSE json_set(metadata_json, '$.replacement_artifact_id', ?)
                   END
               WHERE canonical_key = ?
                 AND status = 'active'
                 AND valid_to IS NULL"""
            + exclude_clause,
            params,
        )
        await self.db.commit()

    # ---- cross-session memory (Lyra) ----

    @_serialized
    async def save_memory(self, persona: str, session_id: str | None, summary: str) -> None:
        await self.db.execute(
            "INSERT INTO memories (persona, session_id, summary, created_at) VALUES (?, ?, ?, ?)",
            (persona, session_id, summary, _now()),
        )
        await self.db.commit()

    async def get_memories(self, persona: str, limit: int = 12) -> list[str]:
        """Most recent memory summaries for a persona, oldest-first for prompt order.

        Summaries saved under the pre-rename id "medusa" belong to "lyra" (D-41)."""
        ids = ("lyra", "medusa") if persona in ("lyra", "medusa") else (persona,)
        cur = await self.db.execute(
            f"SELECT summary FROM memories WHERE persona IN ({','.join('?' * len(ids))}) ORDER BY id DESC LIMIT ?",
            (*ids, limit),
        )
        rows = await cur.fetchall()
        return [r["summary"] for r in reversed(rows)]

    async def has_memory_for_session(self, session_id: str) -> bool:
        cur = await self.db.execute(
            "SELECT 1 FROM memories WHERE session_id = ?", (session_id,)
        )
        return await cur.fetchone() is not None


def adopt_legacy_db(path: Path) -> bool:
    """D-41: if `lyra.db` is missing but the pre-rename `medusa.db` exists beside it, COPY it
    (never move) after a WAL checkpoint, so existing conversations survive the rename.
    `medusa.db` stays in place as a backup. Returns True when a copy was made."""
    import shutil
    import sqlite3

    legacy = path.with_name("medusa.db")
    if path.exists() or not legacy.exists():
        return False
    con = sqlite3.connect(legacy)
    try:
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        con.close()
    shutil.copy2(legacy, path)
    return True
