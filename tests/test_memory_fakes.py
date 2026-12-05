"""Shared fakes for the memory tests (the brain track implements the real UtilityLLM)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.memory.archive import ArchiveWriter, MessageWrite
from backend.memory.index import MemoryIndex
from backend.memory.knowledge import KnowledgeStore
from backend.memory.vectors import BruteForceVectorStore, HashingEmbedder

BASE = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
CONCEPTS = {"biryani": "food", "பிரியாணி": "food"}


class FakeLLM:
    """Scripted UtilityLLM: pops one response per call (dict, or an Exception to raise)."""

    def __init__(self, *responses: Any) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    async def utility_json(self, messages, schema, *, purpose):
        self.calls.append({"messages": messages, "schema": schema, "purpose": purpose})
        response = self.responses.pop(0) if self.responses else {}
        if isinstance(response, Exception):
            raise response
        return response

    def payload(self, call: int = 0) -> dict[str, Any]:
        return json.loads(self.calls[call]["messages"][1]["content"])


def day(n: float) -> str:
    return (BASE + timedelta(days=n)).isoformat()


class Env:
    """db + index + knowledge wired with deterministic embeddings."""

    def __init__(self, db) -> None:
        self.db = db
        self.embedder = HashingEmbedder(dim=128, concepts=CONCEPTS)
        self.vectors = BruteForceVectorStore(db)
        self.index = MemoryIndex(db, self.embedder, self.vectors)
        self.knowledge = KnowledgeStore(db, self.index)

    async def session(self) -> str:
        return await self.db.create_session()

    async def turn(self, sid: str, turn_id: str, user: str, assistant: str | None = None, *, at: float = 0.0, lang: str | None = None):
        items = [MessageWrite(session_id=sid, role="user", content=user, turn_id=turn_id, lang=lang, created_at=day(at))]
        if assistant is not None:
            items.append(MessageWrite(session_id=sid, role="assistant", content=assistant, turn_id=turn_id, created_at=day(at)))
        await ArchiveWriter(self.db).apply(items)

    async def rows(self, sql: str, *params):
        return await self.knowledge.fetch_all(sql, *params)


async def make_services(db, tmp_path, llm=None, *, brain="api", audio=False, graph_writer=None):
    """A fully wired MemoryServices with deterministic embeddings and a tmp audio dir."""
    from backend.config import MemorySettings
    from backend.memory.services import build_memory_services

    settings = MemorySettings(
        MEMORY_JOBS_BRAIN=brain, MEMORY_IDLE_S=0, ARCHIVE_AUDIO=audio, ARCHIVE_AUDIO_DIR=tmp_path / "audio"
    )
    return await build_memory_services(
        db, embedder=HashingEmbedder(dim=128, concepts=CONCEPTS), llm=llm, graph_writer=graph_writer, settings=settings
    )
