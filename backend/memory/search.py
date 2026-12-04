"""Hybrid retrieval (plan 11.4): vec + FTS5 trigram + graph 1-hop, fused with RRF, decayed,
packed into a token budget under a hard deadline. Also serves archive search (no decay)."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field

from backend.db import Database
from backend.memory.text import estimate_tokens, tokenize
from backend.memory.vectors import Embedder, ItemFilter, VectorStore

logger = logging.getLogger(__name__)

RRF_K = 60
_QUOTE_CHARS = 160


class Hit(BaseModel):
    item_id: int
    kind: str
    ref_id: int
    text: str
    lang: str | None = None
    occurred_at: str | None = None
    turn_id: str | None = None
    role: str | None = None
    session_id: str | None = None
    score: float = 0.0
    sources: list[str] = Field(default_factory=list)
    confirmations: int = 1


class MemoryContext(BaseModel):
    lines: list[str] = Field(default_factory=list)
    hits: list[Hit] = Field(default_factory=list)
    tokens: int = 0
    timed_out: bool = False
    sources_used: list[str] = Field(default_factory=list)


def fts_query(text: str) -> str | None:
    """Quote each token (trigram needs >= 3 chars) and add a stem so Tamil suffixes still match."""
    terms: list[str] = []
    for token in tokenize(text):
        for term in (token, token[:-2] if len(token) >= 6 else ""):
            if len(term) >= 3 and term not in terms:
                terms.append(term)
    return " OR ".join('"' + t.replace('"', '""') + '"' for t in terms) or None


def _age_days(occurred_at: str | None, now: datetime) -> float:
    if not occurred_at:
        return 0.0
    try:
        when = datetime.fromisoformat(occurred_at)
    except ValueError:
        return 0.0
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, (now - when).total_seconds() / 86400)


def _quote_date(occurred_at: str | None) -> str:
    try:
        when = datetime.fromisoformat(occurred_at or "")
    except ValueError:
        return ""
    return f"{when.day} {when:%b}"


def format_hit(hit: Hit) -> str:
    if hit.kind == "turn":
        who = "you said" if hit.role == "user" else "I said"
        text = hit.text if len(hit.text) <= _QUOTE_CHARS else hit.text[:_QUOTE_CHARS].rstrip() + "..."
        when = _quote_date(hit.occurred_at)
        return f'{"on " + when if when else "earlier"} {who}: "{text}"'
    return hit.text


class HybridSearch:
    def __init__(
        self,
        db: Database,
        embedder: Embedder | None = None,
        vectors: VectorStore | None = None,
        *,
        tau_days: float = 60.0,
        candidates: int = 20,
        graph_deadline_ms: float = 80.0,
    ) -> None:
        self.db = db
        self.embedder = embedder
        self.vectors = vectors
        self.tau_days = tau_days
        self.candidates = candidates
        self.graph_deadline_ms = graph_deadline_ms

    # ---- single-source rankers: each returns item ids, best first ----

    async def fts_ids(self, query: str, flt: ItemFilter, k: int) -> list[int]:
        match = fts_query(query)
        if match is None:
            return []
        clause, params = flt.sql()
        cur = await self.db.db.execute(
            f"""SELECT mi.id FROM fts_memory
                JOIN memory_items mi ON mi.id = fts_memory.rowid
                WHERE fts_memory MATCH ? AND {clause}
                ORDER BY fts_memory.rank LIMIT ?""",
            (match, *params, k),
        )
        return [int(r["id"]) for r in await cur.fetchall()]

    async def vec_ids(self, query: str, flt: ItemFilter, k: int) -> list[int]:
        if self.embedder is None or self.vectors is None:
            return []
        try:
            vector = (await self.embedder.embed([query], query=True))[0]
        except Exception:
            logger.warning("embedder failed; falling back to lexical retrieval", exc_info=True)  # E20
            return []
        return [item_id for item_id, _ in await self.vectors.search(vector, k, flt)]

    async def graph_ids(self, query: str, flt: ItemFilter, k: int) -> list[int]:
        """Facts one hop from entities named in the query: about them, or about an entity they share an edge with."""
        tokens = set(tokenize(query))
        if not tokens:
            return []
        cur = await self.db.db.execute("SELECT id, name_key, aliases_json FROM entities")
        matched = []
        for row in await cur.fetchall():
            names = [row["name_key"], *json.loads(row["aliases_json"])]
            if any(set(tokenize(n)) and set(tokenize(n)) <= tokens for n in names):
                matched.append(int(row["id"]))
        if not matched:
            return []
        marks = ",".join("?" * len(matched))
        clause, params = flt.sql()
        cur = await self.db.db.execute(
            f"""WITH hop AS (
                    SELECT id FROM entities WHERE id IN ({marks})
                    UNION SELECT dst_id FROM edges WHERE src_id IN ({marks})
                    UNION SELECT src_id FROM edges WHERE dst_id IN ({marks}))
                SELECT mi.id FROM memory_items mi JOIN facts f ON mi.kind = 'fact' AND f.id = mi.ref_id
                WHERE (f.subject_id IN (SELECT id FROM hop) OR f.object_id IN (SELECT id FROM hop))
                  AND {clause}
                ORDER BY f.confidence DESC, f.id DESC LIMIT ?""",
            (*matched, *matched, *matched, *params, k),
        )
        return [int(r["id"]) for r in await cur.fetchall()]

    # ---- fusion ----

    async def _hydrate(self, item_ids: list[int]) -> dict[int, Hit]:
        if not item_ids:
            return {}
        cur = await self.db.db.execute(
            f"""SELECT mi.id, mi.kind, mi.ref_id, mi.text, mi.lang, mi.occurred_at,
                       m.turn_id, m.role, m.session_id, COALESCE(f.confirmations, 1) AS confirmations
                FROM memory_items mi
                LEFT JOIN messages m ON mi.kind = 'turn' AND m.id = mi.ref_id
                LEFT JOIN facts f ON mi.kind = 'fact' AND f.id = mi.ref_id
                WHERE mi.id IN ({','.join('?' * len(item_ids))})""",
            item_ids,
        )
        return {int(r["id"]): Hit(item_id=int(r["id"]), **{k: r[k] for k in r.keys() if k != "id"}) for r in await cur.fetchall()}

    async def hybrid(
        self,
        query: str,
        *,
        flt: ItemFilter | None = None,
        k: int = 10,
        decay: bool = True,
        use_graph: bool = True,
        now: datetime | None = None,
        deadline_s: float | None = None,
    ) -> tuple[list[Hit], bool]:
        """Returns (hits, timed_out). Rankers that miss the deadline are skipped, not awaited."""
        flt = flt or ItemFilter()
        rankers = {
            "fts": asyncio.ensure_future(self.fts_ids(query, flt, self.candidates)),
            "vec": asyncio.ensure_future(self.vec_ids(query, flt, self.candidates)),
        }
        if use_graph:
            rankers["graph"] = asyncio.ensure_future(
                asyncio.wait_for(self.graph_ids(query, flt, self.candidates), self.graph_deadline_ms / 1000)
            )
        done, pending = await asyncio.wait(rankers.values(), timeout=deadline_s)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        scores: dict[int, float] = {}
        sources: dict[int, list[str]] = {}
        for name, task in rankers.items():
            if task not in done or task.cancelled() or task.exception() is not None:
                continue
            for rank, item_id in enumerate(task.result(), start=1):
                scores[item_id] = scores.get(item_id, 0.0) + 1.0 / (RRF_K + rank)
                sources.setdefault(item_id, []).append(name)
        hydrated = await self._hydrate(list(scores))
        current = now or datetime.now(timezone.utc)
        hits = []
        for item_id, score in scores.items():
            hit = hydrated[item_id]
            if decay and hit.confirmations < 2:
                score *= math.exp(-_age_days(hit.occurred_at, current) / self.tau_days)
            hit.score, hit.sources = score, sources[item_id]
            hits.append(hit)
        hits.sort(key=lambda h: (-h.score, -h.item_id))
        return hits[:k], bool(pending)

    async def retrieve_for_prompt(
        self,
        query: str,
        *,
        budget_tokens: int = 180,
        deadline_ms: float = 150.0,
        include_archive: bool = True,
        now: datetime | None = None,
    ) -> MemoryContext:
        """The `memory:` lines for `<now>`: best hits that fit the token budget, within the deadline."""
        kinds = ("fact", "episode", "insight") + (("turn",) if include_archive else ())
        started = time.monotonic()
        hits, timed_out = await self.hybrid(
            query, flt=ItemFilter(kinds=kinds), k=20, now=now, deadline_s=deadline_ms / 1000
        )
        context = MemoryContext(timed_out=timed_out)
        seen: set[str] = set()
        for hit in hits:
            line = format_hit(hit)
            cost = estimate_tokens(line) + 1
            if line in seen or context.tokens + cost > budget_tokens:
                continue
            seen.add(line)
            context.lines.append(line)
            context.hits.append(hit)
            context.tokens += cost
        context.sources_used = sorted({s for h in context.hits for s in h.sources})
        logger.debug("memory retrieval %d ms, %d hits", (time.monotonic() - started) * 1000, len(context.hits))
        return context

    async def archive_search(
        self,
        query: str,
        *,
        mode: Literal["fts", "semantic", "hybrid"] = "hybrid",
        date_from: str | None = None,
        date_to: str | None = None,
        lang: str | None = None,
        k: int = 10,
    ) -> list[Hit]:
        """Quotes from the verbatim archive (user-model 8): no decay, turns only."""
        flt = ItemFilter(kinds=("turn",), date_from=date_from, date_to=date_to, lang=lang)
        if mode == "hybrid":
            return (await self.hybrid(query, flt=flt, k=k, decay=False, use_graph=False))[0]
        ids = await (self.fts_ids if mode == "fts" else self.vec_ids)(query, flt, k)
        hydrated = await self._hydrate(ids)
        hits = []
        for rank, item_id in enumerate(ids, start=1):
            hit = hydrated[item_id]
            hit.score, hit.sources = 1.0 / (RRF_K + rank), [mode]
            hits.append(hit)
        return hits
