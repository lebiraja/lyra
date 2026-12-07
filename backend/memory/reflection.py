"""Nightly reflection (user-model 4.3): insights, routines, style, topics.

Guard rails are enforced here, not trusted to the model: an insight needs >= 2 evidence turns on
>= 2 different days, and nothing about health, sexuality, religion or politics is ever written as an
insight (the schema's `sensitive_category` plus a keyword backstop)."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from backend.db import Database
from backend.memory.interfaces import UtilityLLM
from backend.memory.knowledge import KnowledgeStore
from backend.memory.llm_json import call_validated, window_json
from backend.memory.schemas import ReflectedInsight, ReflectionResult
from backend.memory.text import tokenize

logger = logging.getLogger(__name__)

FULL_TEXT_IMPORTANCE = 4
MAX_TURNS = 200

# Backstop for the model's own category label: whole tokens, English and Tamil.
SENSITIVE_TOKENS = frozenset({
    "depressed", "depression", "anxiety", "anxious", "diagnosis", "diagnosed", "illness", "disease",
    "medication", "therapy", "therapist", "cancer", "pregnant", "disorder", "suicidal",
    "gay", "lesbian", "bisexual", "queer", "sexuality", "sexual",
    "religion", "religious", "god", "pray", "prayer", "church", "temple", "mosque", "hindu", "muslim",
    "christian", "atheist", "politics", "political", "election", "vote", "party",
    "கடவுள்", "மதம்", "அரசியல்", "தேர்தல்", "மனஅழுத்தம்", "அழுத்தம்", "நோய்",
})

SYSTEM_PROMPT = (
    "You are Lyra's reflection step. From the turns, mood history, facts, routines and open loops, write "
    "insights about the user (pattern, change, strength, worry, social), routines, a communication style update, "
    "topics and profile hints. Return only JSON matching the schema. Each insight must cite evidence_turn_ids "
    "from at least two different turns on at least two different days. Never write an insight about health, "
    "sexuality, religion or politics: set sensitive_category instead. Keep names and Tamil in their own script."
)


def is_sensitive(insight: ReflectedInsight) -> bool:
    return insight.sensitive_category != "none" or any(t in SENSITIVE_TOKENS for t in tokenize(insight.text))


class ReflectionJob:
    def __init__(self, db: Database, knowledge: KnowledgeStore, llm: UtilityLLM) -> None:
        self.db = db
        self.knowledge = knowledge
        self.llm = llm

    async def unreflected_importance(self, after_id: int) -> int:
        row = await self.knowledge.fetch_one(
            "SELECT COALESCE(SUM(importance), 0) AS s FROM messages WHERE id > ? AND role = 'user' AND deleted_at IS NULL",
            after_id,
        )
        return int(row["s"])

    async def run(self, after_id: int, now: datetime | None = None) -> dict[str, Any]:
        turns = await self.knowledge.fetch_all(
            """SELECT id, turn_id, content, importance, created_at FROM messages
               WHERE id > ? AND role = 'user' AND deleted_at IS NULL ORDER BY id DESC LIMIT ?""",
            after_id, MAX_TURNS,
        )
        turns.reverse()
        if not turns:
            return {"upto_id": after_id, "skipped": "no new turns"}
        upto_id = turns[-1]["id"]
        result = await call_validated(self.llm, await self._messages(turns), ReflectionResult, purpose="memory_reflect")
        stats = await self._apply(result, turns, (now or datetime.now(timezone.utc)).isoformat())
        return {"upto_id": upto_id, "stats": stats}

    async def _messages(self, turns: list[dict[str, Any]]) -> list[dict[str, str]]:
        facts = await self.knowledge.list_facts(status="active", limit=40)
        payload = {
            "turns": [
                {"turn_id": t["turn_id"], "at": t["created_at"], "importance": t["importance"],
                 "text": t["content"] if (t["importance"] or 0) >= FULL_TEXT_IMPORTANCE else t["content"][:80]}
                for t in turns
            ],
            "mood_last_14_days": await self.knowledge.fetch_all("SELECT * FROM mood_daily ORDER BY day DESC LIMIT 14"),
            "active_facts": [{"predicate": f["predicate"], "object": f["object"]} for f in facts],
            "routines": await self.knowledge.fetch_all("SELECT name, schedule_json FROM routines WHERE valid_to IS NULL"),
            "open_loops": await self.knowledge.fetch_all("SELECT id, text FROM open_loops WHERE status = 'open'"),
        }
        return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": window_json(payload)}]

    async def _evidence_days(self, turn_ids: list[str]) -> tuple[list[str], int]:
        if not turn_ids:
            return [], 0
        rows = await self.knowledge.fetch_all(
            f"SELECT DISTINCT turn_id, substr(created_at, 1, 10) AS day FROM messages "
            f"WHERE deleted_at IS NULL AND turn_id IN ({','.join('?' * len(turn_ids))})",
            *turn_ids,
        )
        return sorted({r["turn_id"] for r in rows}), len({r["day"] for r in rows})

    async def _apply(self, result: ReflectionResult, turns: list[dict[str, Any]], now: str) -> dict[str, int]:
        stats = {"insights": 0, "insights_dropped": 0, "routines": 0, "topics": 0}
        async with self.db.transaction():
            for insight in result.insights:
                evidence, days = await self._evidence_days(insight.evidence_turn_ids)
                if is_sensitive(insight) or len(evidence) < 2 or days < 2:
                    stats["insights_dropped"] += 1
                    continue
                saved = await self.knowledge.upsert_insight(
                    kind=insight.kind, text=insight.text, evidence=evidence, confidence=insight.confidence,
                    period_from=turns[0]["created_at"], period_to=turns[-1]["created_at"],
                )
                stats["insights"] += saved is not None
            for routine in result.routines:
                evidence, _ = await self._evidence_days(routine.evidence_turn_ids)
                await self.knowledge.upsert_routine(
                    name=routine.name, schedule=routine.schedule.model_dump(by_alias=True, exclude_none=True),
                    evidence=evidence, confidence=routine.confidence,
                )
                stats["routines"] += 1
            if result.style is not None or result.profile_hints:
                style = {**(await self.knowledge.latest_style() or {}),
                         **(result.style.model_dump(exclude_none=True, exclude_defaults=True) if result.style else {})}
                if result.profile_hints:
                    style["profile_hints"] = result.profile_hints
                await self.knowledge.save_style(style)
            for topic in result.topics:
                ids = [e["id"] for name in topic.entities if (e := await self.knowledge.find_entity(name))]
                await self.knowledge.upsert_topic(label=topic.label, entity_ids=ids, seen_at=turns[-1]["created_at"], turns=len(turns))
                stats["topics"] += 1
        return stats
