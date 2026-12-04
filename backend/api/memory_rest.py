"""Memory, archive and forget REST endpoints (plan 14, user-model 8).

The integrator mounts `router` and sets `app.state.memory` to a `MemoryServices`. Errors use the
plan's `{error: {code, message}}` shape."""

from __future__ import annotations

import json
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from backend.memory.export import DEFAULT_INCLUDE, GROUPS, export_zip
from backend.memory.services import MemoryServices

router = APIRouter()


def _svc(request: Request) -> MemoryServices:
    return request.app.state.memory


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


class FactPatch(BaseModel):
    object: str | None = Field(default=None, min_length=1)
    confidence: float | None = Field(default=None, ge=0, le=1)


class ForgetBody(BaseModel):
    scope: Literal["last_turn", "all"]
    include_conversations: bool = False
    confirm: bool = False  # server-side guard for the UI's double confirmation


class TurnPatch(BaseModel):
    text: str = Field(min_length=1)
    role: Literal["user", "assistant"] = "user"


# ---- facts ----

@router.get("/api/memory/facts")
async def list_facts(
    request: Request,
    status: Literal["active", "superseded", "deleted", "all"] = "active",
    q: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict:
    facts = await _svc(request).knowledge.list_facts(status=None if status == "all" else status, q=q, limit=limit, offset=offset)
    return {"facts": facts}


@router.patch("/api/memory/facts/{fact_id}", response_model=None)
async def patch_fact(request: Request, fact_id: int, body: FactPatch):
    if body.object is None and body.confidence is None:
        return _error(422, "empty_patch", "Nothing to change: send object and/or confidence.")
    fact = await _svc(request).knowledge.edit_fact(fact_id, object=body.object, confidence=body.confidence)
    return fact if fact is not None else _error(404, "not_found", f"No fact {fact_id}.")


@router.delete("/api/memory/facts/{fact_id}", response_model=None)
async def delete_fact(request: Request, fact_id: int):
    if not await _svc(request).knowledge.delete_fact(fact_id):
        return _error(404, "not_found", f"No fact {fact_id}.")
    return {"deleted": fact_id}


# ---- notebook views ----

@router.get("/api/memory/episodes")
async def list_episodes(
    request: Request,
    from_: Annotated[str | None, Query(alias="from")] = None,
    to: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
) -> dict:
    clauses, params = [], []
    if from_:
        clauses.append("ended_at >= ?")
        params.append(from_)
    if to:
        clauses.append("ended_at <= ?")
        params.append(to)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = await _svc(request).knowledge.fetch_all(f"SELECT * FROM episodes {where} ORDER BY id DESC LIMIT ?", *params, limit)
    for row in rows:
        for key in ("people_json", "topics_json", "evidence_json"):
            row[key.removesuffix("_json")] = json.loads(row.pop(key))
    return {"episodes": rows}


@router.get("/api/memory/patterns")
async def patterns(request: Request) -> dict:
    knowledge = _svc(request).knowledge
    routines = await knowledge.fetch_all("SELECT * FROM routines WHERE valid_to IS NULL ORDER BY confidence DESC")
    for row in routines:
        row["schedule"] = json.loads(row.pop("schedule_json"))
        row["evidence"] = json.loads(row.pop("evidence_json"))
    insights = await knowledge.fetch_all("SELECT * FROM insights WHERE status = 'active' ORDER BY id DESC")
    for row in insights:
        row["evidence"] = json.loads(row.pop("evidence_json"))
    return {"routines": routines, "insights": insights, "style": await knowledge.latest_style()}


@router.get("/api/memory/profile")
async def profile(request: Request) -> dict:
    latest = await _svc(request).knowledge.latest_profile()
    return {"version": latest["version"], "text": latest["text"], "created_at": latest["created_at"]} if latest else {"version": None, "text": "", "created_at": None}


@router.get("/api/memory/entities")
async def entities(request: Request) -> dict:
    rows = await _svc(request).knowledge.fetch_all("SELECT * FROM entities ORDER BY updated_at DESC")
    for row in rows:
        row["aliases"] = json.loads(row.pop("aliases_json"))
    return {"entities": rows}


@router.delete("/api/memory/entities/{entity_id}", response_model=None)
async def forget_person(request: Request, entity_id: int):
    counts = await _svc(request).admin.forget_person(entity_id)
    return {"forgotten": entity_id, **counts} if counts is not None else _error(404, "not_found", f"No entity {entity_id}.")


# ---- forget / export ----

@router.post("/api/memory/forget", response_model=None)
async def forget(request: Request, body: ForgetBody):
    admin = _svc(request).admin
    if body.scope == "last_turn":
        turn_id = await admin.forget_last_turn()
        return {"scope": "last_turn", "turn_id": turn_id}
    if not body.confirm:
        return _error(400, "confirmation_required", "Forgetting everything needs confirm=true.")
    await admin.forget_all(include_conversations=body.include_conversations)
    return {"scope": "all", "include_conversations": body.include_conversations}


@router.get("/api/memory/export", response_model=None)
async def export(request: Request, include: str = ",".join(DEFAULT_INCLUDE)):
    groups = tuple(g for g in include.split(",") if g)
    if not groups or set(groups) - set(GROUPS) - {"audio"}:
        return _error(422, "bad_include", f"include must be a comma list of {sorted([*GROUPS, 'audio'])}.")
    svc = _svc(request)
    data = await export_zip(svc.db, groups, svc.audio)
    return Response(data, media_type="application/zip", headers={"Content-Disposition": 'attachment; filename="lyra-memory.zip"'})


# ---- archive ----

@router.get("/api/archive/search", response_model=None)
async def archive_search(
    request: Request,
    q: Annotated[str, Query(min_length=1)],
    from_: Annotated[str | None, Query(alias="from")] = None,
    to: str | None = None,
    lang: str | None = None,
    mode: Literal["fts", "semantic", "hybrid"] = "hybrid",
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
):
    hits = await _svc(request).search.archive_search(q, mode=mode, date_from=from_, date_to=to, lang=lang, k=limit)
    return {"mode": mode, "hits": [h.model_dump() for h in hits]}


@router.get("/api/archive/turns/{turn_id}", response_model=None)
async def get_turn(request: Request, turn_id: str):
    turn = await _svc(request).admin.get_turn(turn_id)
    return turn if turn is not None else _error(404, "not_found", f"No turn {turn_id}.")


@router.patch("/api/archive/turns/{turn_id}", response_model=None)
async def correct_turn(request: Request, turn_id: str, body: TurnPatch):
    turn = await _svc(request).admin.correct_turn(turn_id, body.text, body.role)
    return turn if turn is not None else _error(404, "not_found", f"No {body.role} message in turn {turn_id}.")


@router.delete("/api/archive/turns/{turn_id}", response_model=None)
async def delete_turn(request: Request, turn_id: str):
    outcome = await _svc(request).admin.delete_turn(turn_id)
    if outcome == "missing":
        return _error(404, "not_found", f"No turn {turn_id}.")
    return JSONResponse({"turn_id": turn_id, "status": outcome}, status_code=200 if outcome == "purged" else 202)
