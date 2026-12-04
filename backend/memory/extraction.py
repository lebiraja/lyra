"""Idle extraction (D-31, plan 7.6 + user-model 4.2): a window of archive turns -> facts, entities,
an episode, importance, open loops, Lyra's self-statements, boundaries and disclosure depth."""

from __future__ import annotations

import logging
from collections import Counter
from typing import Any

from backend.db import Database
from backend.memory.interfaces import UtilityLLM
from backend.memory.knowledge import KnowledgeStore
from backend.memory.llm_json import call_validated, window_json
from backend.memory.schemas import ExtractionResult
from backend.memory.text import slug

logger = logging.getLogger(__name__)

WINDOW_TURNS = 60
UNAVAILABLE = "[voice message, transcript unavailable]"

SYSTEM_PROMPT = (
    "You extract durable memory from a conversation between a user and Lyra, a voice companion. "
    "Return only JSON that matches the schema. Keep names and Tamil words in the script they were written in. "
    "Every fact must list source_turn_ids taken from the turns provided. Use negates=true when the user takes "
    "back something in known_facts, and reuse a known canonical_key to update it. "
    "Do not infer health, sexuality, religion or politics unless the user said it in those words. "
    "importance is 1-10 per user turn. open_loops are things worth following up later (exams, plans, worries, "
    "promises). closed_loops use ids from open_loops_known. lyra_self lists things Lyra said about herself. "
    "boundaries are things the user asked Lyra not to bring up or do. disclosure_depth: 0 small talk, "
    "1 preferences, 2 personal events or feelings, 3 vulnerabilities."
)


class ExtractionJob:
    def __init__(self, db: Database, knowledge: KnowledgeStore, llm: UtilityLLM) -> None:
        self.db = db
        self.knowledge = knowledge
        self.llm = llm

    async def run(self, session_id: str, after_id: int, until_id: int | None = None) -> dict[str, Any]:
        cur = await self.db.db.execute(
            """SELECT id, turn_id, role, content, lang, created_at FROM messages
               WHERE session_id = ? AND id > ? AND id <= ? AND deleted_at IS NULL ORDER BY id LIMIT ?""",
            (session_id, after_id, until_id if until_id is not None else 2**62, WINDOW_TURNS),
        )
        turns = [dict(r) for r in await cur.fetchall()]
        if not turns:
            return {"upto_id": after_id}
        upto_id = turns[-1]["id"]
        usable = [t for t in turns if t["content"] != UNAVAILABLE]
        user_turns = [t for t in usable if t["role"] == "user"]
        if not user_turns:
            return {"upto_id": upto_id, "skipped": "no user turns"}

        result = await call_validated(self.llm, await self._messages(usable), ExtractionResult, purpose="memory_extract")
        stats = await self._apply(result, session_id, usable, user_turns)
        return {"upto_id": upto_id, "stats": stats}

    async def _messages(self, turns: list[dict[str, Any]]) -> list[dict[str, str]]:
        facts = await self.knowledge.list_facts(status="active", limit=60)
        loops = await self.knowledge.fetch_all(
            "SELECT id, text FROM open_loops WHERE status IN ('open', 'followed_up') ORDER BY id DESC LIMIT 20"
        )
        payload = {
            "turns": [{"turn_id": t["turn_id"], "role": t["role"], "text": t["content"], "at": t["created_at"]} for t in turns],
            "known_facts": [{"canonical_key": f["canonical_key"], "predicate": f["predicate"], "object": f["object"]} for f in facts],
            "open_loops_known": loops,
        }
        return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": window_json(payload)}]

    async def _apply(
        self, result: ExtractionResult, session_id: str, turns: list[dict[str, Any]], user_turns: list[dict[str, Any]]
    ) -> dict[str, int]:
        by_turn = {t["turn_id"]: t for t in turns}
        sole_user_turn = [user_turns[0]["turn_id"]] if len(user_turns) == 1 else []
        stats: Counter[str] = Counter()

        def evidence_of(ids: list[str]) -> list[str]:
            return [i for i in ids if i in by_turn] or sole_user_turn

        async with self.db.transaction():
            entity_types = {}
            for entity in result.entities:
                await self.knowledge.get_or_create_entity(entity.name, entity.type, entity.aliases)
                entity_types[entity.name.casefold()] = entity.type
            for fact in result.facts:
                evidence = evidence_of(fact.source_turn_ids)
                if not evidence:
                    stats["facts_dropped_no_evidence"] += 1
                    continue
                outcome = await self.knowledge.apply_fact(
                    subject=fact.subject, predicate=fact.predicate, object=fact.object, evidence=evidence,
                    confidence=fact.confidence, canonical_key=fact.canonical_key, negates=fact.negates,
                    valid_from=fact.valid_from or by_turn[evidence[0]]["created_at"], valid_to=fact.valid_to,
                    session_id=session_id, lang=fact.lang or by_turn[evidence[0]]["lang"],
                    entity_type=entity_types.get(fact.subject.casefold(), "person"),
                )
                stats[f"facts_{outcome}"] += 1
            for boundary in result.boundaries:
                evidence = evidence_of([boundary.source_turn_id] if boundary.source_turn_id else [])
                if not evidence:
                    stats["boundaries_dropped_no_evidence"] += 1
                    continue
                await self.knowledge.apply_fact(
                    subject="user", predicate="boundary", object=boundary.text, evidence=evidence, confidence=1.0,
                    canonical_key=f"boundary:{slug(boundary.text)}", session_id=session_id,
                    valid_from=by_turn[evidence[0]]["created_at"], lang=by_turn[evidence[0]]["lang"],
                )
                stats["boundaries"] += 1
            for loop in result.open_loops:
                ids = [e["id"] for name in loop.entities if (e := await self.knowledge.find_entity(name))]
                await self.knowledge.add_open_loop(
                    text=loop.text, kind=loop.kind, due_at=loop.due_at, entity_ids=ids,
                    source_turn_id=(evidence_of([loop.source_turn_id] if loop.source_turn_id else []) or [None])[0],
                )
                stats["open_loops"] += 1
            for closed in result.closed_loops:
                if await self.knowledge.set_loop_status(closed.open_loop_id, "closed"):
                    stats["loops_closed"] += 1
            for item in result.lyra_self:
                turn = by_turn.get(item.turn_id or "")
                if turn is None or turn["role"] != "assistant":
                    continue
                await self.knowledge.add_lyra_self(
                    statement=item.statement, topic=item.topic, said_at=turn["created_at"], turn_id=turn["turn_id"]
                )
                stats["lyra_self"] += 1
            await self.knowledge.set_importance({i.turn_id: i.score for i in result.importance if i.turn_id in by_turn})
            if result.episode_note:
                langs = Counter(t["lang"] for t in user_turns if t["lang"])
                await self.knowledge.add_episode(
                    session_id=session_id, started_at=turns[0]["created_at"], ended_at=turns[-1]["created_at"],
                    summary=result.episode_note, mood=result.mood.label if result.mood else None,
                    lang=langs.most_common(1)[0][0] if langs else None,
                    people=[e.name for e in result.entities if e.type == "person"], topics=[],
                    evidence=[t["turn_id"] for t in user_turns],
                )
                stats["episodes"] += 1
            await self.knowledge.bump_disclosure(result.disclosure_depth)
        return dict(stats)
