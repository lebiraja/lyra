"""Profile (L4, user-model 4.5): <= 300 tokens of fixed sections Lyra reads at session start.

Composed deterministically from L2/L3 so it is stable (prefix-cache friendly), diffable and never
needs a model. Boundaries are reserved first and are never truncated, even over budget."""

from __future__ import annotations

import json

from backend.db import Database
from backend.memory.knowledge import KnowledgeStore, fact_text
from backend.memory.text import estimate_tokens


def _describe_schedule(schedule: dict) -> str:
    span = f" {schedule['from']}-{schedule['to']}" if schedule.get("from") and schedule.get("to") else ""
    return span


def _style_line(style: dict) -> str:
    parts = []
    if style.get("tanglish_ratio") is not None:
        parts.append(f"Tanglish ratio {style['tanglish_ratio']}")
    if style.get("prefers_reply_length"):
        parts.append(f"likes {style['prefers_reply_length']} replies")
    if style.get("humour"):
        parts.append(f"humour: {style['humour']}")
    if style.get("slang"):
        parts.append("says " + ", ".join(style["slang"][:4]))
    return ", ".join(parts)


async def build_profile(db: Database, knowledge: KnowledgeStore, max_tokens: int = 300) -> tuple[str, list[int]]:
    """Returns (text, ids of the facts used)."""
    used_facts: list[int] = []
    facts = await knowledge.fetch_all(
        """SELECT f.*, e.name AS subject_name FROM facts f LEFT JOIN entities e ON e.id = f.subject_id
           WHERE f.status = 'active' AND f.valid_to IS NULL ORDER BY f.confirmations DESC, f.confidence DESC, f.id DESC"""
    )
    boundaries = [f for f in facts if f["predicate"] == "boundary"]
    about_user = [f for f in facts if f["predicate"] != "boundary" and f["subject_id"] is None and f["object_id"] is None]
    about_people = [f for f in facts if f["predicate"] != "boundary" and (f["subject_id"] is not None or f["object_id"] is not None)]

    now_lines = [
        f"{loop['text']}" + (f" (due {loop['due_at'][:10]})" if loop["due_at"] else "")
        for loop in await knowledge.fetch_all(
            "SELECT text, due_at FROM open_loops WHERE status IN ('open', 'followed_up') ORDER BY due_at IS NULL, due_at LIMIT 4"
        )
    ]
    # Rolling per-session summaries feed the profile here and nowhere else (audit 3.3).
    recent = list(dict.fromkeys([
        *(await db.get_memories("lyra", limit=3)),
        *[e["summary"] for e in reversed(await knowledge.fetch_all("SELECT summary FROM episodes ORDER BY id DESC LIMIT 3"))],
    ]))[-3:]
    routines = [
        r["name"] + _describe_schedule(json.loads(r["schedule_json"]))
        for r in await knowledge.fetch_all("SELECT name, schedule_json FROM routines WHERE valid_to IS NULL ORDER BY confidence DESC LIMIT 3")
    ]
    style = await knowledge.latest_style()
    lyra_self = [r["statement"] for r in await knowledge.fetch_all(
        "SELECT statement FROM lyra_self WHERE status = 'active' ORDER BY said_at DESC LIMIT 5")]

    def line(f: dict) -> str:
        return fact_text(f["subject_name"], f["predicate"], f["object"])

    sections: list[tuple[str, str, list[str], list[int]]] = [
        ("Who he is", "who", [line(f) for f in about_user[:8]], [f["id"] for f in about_user[:8]]),
        ("People", "people", [line(f) for f in about_people[:6]], [f["id"] for f in about_people[:6]]),
        ("Right now", "now", [*now_lines, *[f"recently: {s}" for s in recent]], []),
        ("Routines", "routines", routines, []),
        ("How he talks", "style", [_style_line(style)] if style and _style_line(style) else [], []),
        ("Boundaries", "boundaries", [f["object"] for f in boundaries], [f["id"] for f in boundaries]),
        ("What I've said about myself", "self", lyra_self, []),
    ]
    rendered: dict[str, str] = {}
    budget = max_tokens
    ordered = [s for s in sections if s[1] == "boundaries"] + [s for s in sections if s[1] != "boundaries"]
    for header, key, lines, fact_ids in ordered:
        kept: list[str] = []
        kept_ids: list[int] = []
        cost = estimate_tokens(header + ":") + 1 if lines else 0
        for index, text in enumerate(lines):
            item_cost = estimate_tokens(f"- {text}") + 1
            if key != "boundaries" and cost + item_cost > budget:
                break
            kept.append(text)
            if fact_ids:
                kept_ids.append(fact_ids[index])
            cost += item_cost
        if kept:
            rendered[key] = f"{header}:\n" + "\n".join(f"- {t}" for t in kept)
            used_facts += kept_ids
            budget -= cost
        budget = max(budget, 0)
    text = "\n".join(rendered[s[1]] for s in sections if s[1] in rendered)
    return text, used_facts
