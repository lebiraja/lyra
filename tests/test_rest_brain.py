import aiosqlite
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api import rest
from backend.config import settings
from backend.core.brain.egress import EgressLog


def _client(tmp_path):
    import asyncio

    async def mk():
        conn = await aiosqlite.connect(tmp_path / "e.db")
        log = EgressLog(conn)
        await log.ensure_table()
        await log.record(turn_id="t1", purpose="reply", provider="p", model="m", bytes_out=10, body_sha256="ab" * 32)
        return log

    app = FastAPI()
    app.state.egress_log = asyncio.run(mk())
    app.include_router(rest.router, prefix="/api")
    return TestClient(app)


def test_egress_endpoint_lists_calls_without_bodies(tmp_path):
    body = _client(tmp_path).get("/api/brain/egress").json()
    assert body["recent"][0]["turn_id"] == "t1"
    assert "body" not in body["recent"][0]
    assert set(body) >= {"enabled", "provider", "spend_today_usd", "daily_cap_usd", "recent"}


def test_kill_switch_toggles_setting(tmp_path):
    c = _client(tmp_path)
    try:
        assert c.patch("/api/brain/egress", json={"enabled": False}).json() == {"enabled": False}
        assert settings.BRAIN_ENABLED is False
    finally:
        settings.BRAIN_ENABLED = True
