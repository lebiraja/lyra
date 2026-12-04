"""REST endpoints: health + session management."""

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from backend.config import settings

router = APIRouter()


@router.get("/health")
async def health(request: Request):
    app = request.app
    llm_ok = await app.state.llm.healthy()
    brain_breaker = getattr(app.state, "brain_breaker", None)
    memory = getattr(app.state, "memory", None)
    memory_ok = (
        await app.state.graph_store.healthy()
        if getattr(app.state, "graph_store", None) is not None
        else None
    )
    return {
        "status": "healthy" if app.state.ready and llm_ok else "degraded",
        "engines_loaded": app.state.ready,
        "llm_reachable": llm_ok,
        "semantic_memory_reachable": memory_ok,
        "latency_ms": app.state.stats.last,
        "brain": {
            "provider": settings.BRAIN_PROVIDER,
            "enabled": settings.BRAIN_ENABLED,
            "breaker": brain_breaker.snapshot() if brain_breaker is not None else None,
        },
        "memory": memory.health if memory is not None else None,
    }


@router.get("/brain/egress")
async def brain_egress(request: Request):
    """What was sent to the brain API (sizes and hashes only, never bodies) + the kill switch (D-51)."""
    log = request.app.state.egress_log
    return {
        "enabled": settings.BRAIN_ENABLED,
        "provider": settings.BRAIN_PROVIDER,
        "spend_today_usd": round(await log.daily_spend(), 4),
        "daily_cap_usd": settings.BRAIN_DAILY_USD_CAP,
        "recent": await log.recent(50),
    }


class EgressToggle(BaseModel):
    enabled: bool


@router.patch("/brain/egress")
async def set_brain_enabled(body: EgressToggle):
    """Kill switch: stops every outbound brain call at once (canned lines / text mode until re-enabled)."""
    settings.BRAIN_ENABLED = body.enabled
    return {"enabled": settings.BRAIN_ENABLED}


@router.get("/personas")
async def list_personas(request: Request):
    """The conversational modes the user can choose before a conversation."""
    return {"personas": request.app.state.personas.list()}


@router.get("/sessions")
async def list_sessions(request: Request):
    return {"sessions": await request.app.state.store.list_sessions()}


@router.get("/sessions/{session_id}/messages")
async def get_messages(session_id: str, request: Request):
    store = request.app.state.store
    if not await store.session_exists(session_id):
        raise HTTPException(status_code=404, detail="Session not found")
    return {"session_id": session_id, "messages": await store.get_messages(session_id)}


@router.get("/sessions/{session_id}/events")
async def get_events(session_id: str, request: Request):
    store = request.app.state.store
    if not await store.session_exists(session_id):
        raise HTTPException(status_code=404, detail="Session not found")
    return {"session_id": session_id, "events": await store.get_events(session_id)}


@router.get("/memory/artifacts")
async def list_memory_artifacts(request: Request):
    store = request.app.state.store
    return {
        "artifacts": await store.list_memory_artifacts(limit=100),
    }


@router.delete("/sessions/{session_id}")
async def delete_session(session_id: str, request: Request):
    if not await request.app.state.store.delete_session(session_id):
        raise HTTPException(status_code=404, detail="Session not found")
    return {"deleted": session_id}
