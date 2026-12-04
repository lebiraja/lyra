"""REST router for memory, archive and forget (plan 14, user-model 8)."""

import io
import json
import zipfile

import httpx
import pytest
from fastapi import FastAPI

from backend.api.memory_rest import router
from tests.test_memory_fakes import FakeLLM, day, make_services

TAMIL = "எனக்கு பிரியாணி ரொம்ப பிடிக்கும்"


@pytest.fixture
async def svc(db, tmp_path):
    return await make_services(db, tmp_path, FakeLLM())


@pytest.fixture
async def client(svc):
    app = FastAPI()
    app.include_router(router)
    app.state.memory = svc
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c


async def seed(svc):
    sid = await svc.db.create_session()
    from backend.memory.archive import MessageWrite

    await svc.archive.apply([
        MessageWrite(session_id=sid, role="user", content=TAMIL, turn_id="t1", lang="ta", created_at=day(0)),
        MessageWrite(session_id=sid, role="assistant", content="Nice, noted.", turn_id="t1", created_at=day(0)),
        MessageWrite(session_id=sid, role="user", content="I work at Acme", turn_id="t2", lang="en", created_at=day(40)),
    ])
    await svc.knowledge.apply_fact(predicate="likes", object="biryani", evidence=["t1"], canonical_key="l", lang="ta")
    await svc.knowledge.apply_fact(predicate="works_at", object="Acme", evidence=["t2"], canonical_key="w")
    await svc.index.embed_pending()
    return sid


def err(resp, status, code):
    assert resp.status_code == status
    assert resp.json()["error"]["code"] == code


# ---- facts ----

async def test_facts_list_search_patch_delete(client, svc):
    await seed(svc)
    facts = (await client.get("/api/memory/facts")).json()["facts"]
    assert {f["object"] for f in facts} == {"biryani", "Acme"}
    assert [f["object"] for f in (await client.get("/api/memory/facts", params={"q": "acm"})).json()["facts"]] == ["Acme"]
    assert len((await client.get("/api/memory/facts", params={"status": "all", "limit": 1})).json()["facts"]) == 1
    fid = facts[0]["id"]

    patched = await client.patch(f"/api/memory/facts/{fid}", json={"object": "tea", "confidence": 0.9})
    assert patched.json()["object"] == "tea" and patched.json()["confidence"] == 0.9
    err(await client.patch(f"/api/memory/facts/{fid}", json={}), 422, "empty_patch")
    assert (await client.patch(f"/api/memory/facts/{fid}", json={"confidence": 5})).status_code == 422
    err(await client.patch("/api/memory/facts/999", json={"object": "x"}), 404, "not_found")

    assert (await client.delete(f"/api/memory/facts/{fid}")).json() == {"deleted": fid}
    err(await client.delete(f"/api/memory/facts/{fid}"), 404, "not_found")
    assert fid not in [f["id"] for f in (await client.get("/api/memory/facts")).json()["facts"]]
    assert (await client.get("/api/memory/facts", params={"status": "deleted"})).json()["facts"][0]["id"] == fid


# ---- notebook views ----

async def test_episodes_patterns_profile(client, svc):
    await svc.knowledge.add_episode(session_id=None, started_at=day(0), ended_at=day(1), summary="Early", mood="calm", lang="en", people=["Priya"], topics=[], evidence=["t1"])
    await svc.knowledge.add_episode(session_id=None, started_at=day(9), ended_at=day(10), summary="Late", mood=None, lang="ta", people=[], topics=[], evidence=["t2"])
    episodes = (await client.get("/api/memory/episodes")).json()["episodes"]
    assert [e["summary"] for e in episodes] == ["Late", "Early"] and episodes[1]["people"] == ["Priya"] and episodes[1]["evidence"] == ["t1"]
    ranged = (await client.get("/api/memory/episodes", params={"from": day(5), "to": day(20)})).json()["episodes"]
    assert [e["summary"] for e in ranged] == ["Late"]
    assert [e["summary"] for e in (await client.get("/api/memory/episodes", params={"to": day(2)})).json()["episodes"]] == ["Early"]

    await svc.knowledge.upsert_insight(kind="pattern", text="Codes late", evidence=["a", "b"], confidence=0.6)
    await svc.knowledge.upsert_routine(name="coding", schedule={"from": "21:00"}, evidence=["a"], confidence=0.7)
    await svc.knowledge.save_style({"humour": "dry"})
    body = (await client.get("/api/memory/patterns")).json()
    assert body["insights"][0]["text"] == "Codes late" and body["routines"][0]["schedule"] == {"from": "21:00"}
    assert body["style"] == {"humour": "dry"}

    assert (await client.get("/api/memory/profile")).json() == {"version": None, "text": "", "created_at": None}
    await svc.knowledge.save_profile("Who he is:\n- likes tea", [])
    assert (await client.get("/api/memory/profile")).json()["version"] == 1


# ---- forget ----

async def test_forget_last_turn_and_all(client, svc):
    await seed(svc)
    r = await client.post("/api/memory/forget", json={"scope": "last_turn"})
    assert r.json() == {"scope": "last_turn", "turn_id": "t2"}
    assert [f["object"] for f in (await client.get("/api/memory/facts")).json()["facts"]] == ["biryani"]

    err(await client.post("/api/memory/forget", json={"scope": "all"}), 400, "confirmation_required")
    assert (await client.get("/api/memory/facts")).json()["facts"]  # nothing was touched
    ok = await client.post("/api/memory/forget", json={"scope": "all", "confirm": True})
    assert ok.json() == {"scope": "all", "include_conversations": False}
    assert (await client.get("/api/memory/facts")).json()["facts"] == []
    assert (await client.get("/api/archive/search", params={"q": "பிரியாணி", "mode": "fts"})).json()["hits"]  # conversations kept
    await client.post("/api/memory/forget", json={"scope": "all", "confirm": True, "include_conversations": True})
    assert (await client.get("/api/archive/search", params={"q": "பிரியாணி", "mode": "fts"})).json()["hits"] == []
    assert (await client.post("/api/memory/forget", json={"scope": "last_turn"})).json()["turn_id"] is None
    assert (await client.post("/api/memory/forget", json={"scope": "bogus"})).status_code == 422


async def test_entities_and_forget_a_person(client, svc):
    priya = await svc.knowledge.get_or_create_entity("Priya", "person", ["தங்கை"])
    await svc.knowledge.apply_fact(subject="Priya", predicate="works_as", object="doctor", evidence=["t1"], canonical_key="d")
    ents = (await client.get("/api/memory/entities")).json()["entities"]
    assert ents[0]["name"] == "Priya" and ents[0]["aliases"] == ["தங்கை"]
    result = (await client.delete(f"/api/memory/entities/{priya}")).json()
    assert result["forgotten"] == priya and result["facts"] == 1
    assert (await client.get("/api/memory/entities")).json()["entities"] == []
    err(await client.delete(f"/api/memory/entities/{priya}"), 404, "not_found")


# ---- export ----

async def test_export_returns_a_zip(client, svc):
    await seed(svc)
    r = await client.get("/api/memory/export")
    assert r.headers["content-type"] == "application/zip" and "lyra-memory.zip" in r.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        messages = [json.loads(line) for line in z.read("messages.jsonl").decode().splitlines()]
    assert [m["content"] for m in messages][0] == TAMIL
    only = await client.get("/api/memory/export", params={"include": "knowledge"})
    with zipfile.ZipFile(io.BytesIO(only.content)) as z:
        assert "facts.jsonl" in z.namelist() and "messages.jsonl" not in z.namelist()
    err(await client.get("/api/memory/export", params={"include": "nope"}), 422, "bad_include")
    err(await client.get("/api/memory/export", params={"include": ""}), 422, "bad_include")


# ---- archive ----

async def test_archive_search_modes_and_filters(client, svc):
    await seed(svc)
    fts = (await client.get("/api/archive/search", params={"q": "பிரியாணி", "mode": "fts"})).json()
    assert fts["mode"] == "fts" and fts["hits"][0]["text"] == TAMIL and fts["hits"][0]["turn_id"] == "t1"
    sem = (await client.get("/api/archive/search", params={"q": "biryani", "mode": "semantic"})).json()["hits"]
    assert sem[0]["text"] == TAMIL  # cross-lingual through the vectors
    hybrid = (await client.get("/api/archive/search", params={"q": "Acme work"})).json()["hits"]
    assert hybrid[0]["text"] == "I work at Acme" and hybrid[0]["kind"] == "turn"
    window = (await client.get("/api/archive/search", params={"q": "பிரியாணி Acme", "mode": "fts", "from": day(20)})).json()["hits"]
    assert [h["turn_id"] for h in window] == ["t2"]  # the date window drops the Tamil turn from 40 days earlier
    late = (await client.get("/api/archive/search", params={"q": "Acme", "mode": "fts", "from": day(20), "lang": "en"})).json()["hits"]
    assert [h["turn_id"] for h in late] == ["t2"]
    assert (await client.get("/api/archive/search", params={"q": "Acme", "mode": "fts", "to": day(5)})).json()["hits"] == []
    assert (await client.get("/api/archive/search", params={"q": ""})).status_code == 422
    assert (await client.get("/api/archive/search", params={"q": "x", "mode": "magic"})).status_code == 422


async def test_turn_get_patch_delete(client, svc):
    await seed(svc)
    turn = (await client.get("/api/archive/turns/t1")).json()
    assert [m["role"] for m in turn["messages"]] == ["user", "assistant"]
    assert turn["derived"]["facts"][0]["object"] == "biryani"
    err(await client.get("/api/archive/turns/ghost"), 404, "not_found")

    patched = await client.patch("/api/archive/turns/t2", json={"text": "I work at Beta"})
    assert patched.json()["messages"][0]["content"] == "I work at Beta"
    assert (await client.get("/api/memory/facts", params={"q": "Acme"})).json()["facts"] == []
    err(await client.patch("/api/archive/turns/t2", json={"text": "x", "role": "assistant"}), 404, "not_found")
    assert (await client.patch("/api/archive/turns/t2", json={"text": ""})).status_code == 422

    deleted = await client.delete("/api/archive/turns/t1")
    assert deleted.status_code == 200 and deleted.json() == {"turn_id": "t1", "status": "purged"}
    err(await client.get("/api/archive/turns/t1"), 404, "not_found")
    assert (await client.get("/api/memory/facts")).json()["facts"] == []
    err(await client.delete("/api/archive/turns/t1"), 404, "not_found")


async def test_a_failed_purge_answers_202_and_stays_hidden(client, svc, monkeypatch):
    await seed(svc)

    async def broken(con, turn_id):
        raise OSError("disk")

    monkeypatch.setattr(svc.admin, "_strip_turn", broken)
    r = await client.delete("/api/archive/turns/t1")
    assert r.status_code == 202 and r.json()["status"] == "pending_purge"
    err(await client.get("/api/archive/turns/t1"), 404, "not_found")
    assert (await client.get("/api/archive/search", params={"q": "பிரியாணி", "mode": "fts"})).json()["hits"] == []
