"""Neo4j projection through graph_outbox: idempotent MERGE, outbox accumulates while down (E21)."""

import pytest

from backend.memory.graph import GraphProjector, Neo4jGraphWriter, enqueue_full_projection
from tests.test_memory_fakes import Env


class Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.down = False

    async def run(self, cypher, params):
        if self.down:
            raise ConnectionError("neo4j down")
        self.calls.append((cypher, params))


@pytest.fixture
def env(db) -> Env:
    return Env(db)


async def outbox(env):
    return await env.rows("SELECT op, entity, row_id, attempts, done_at FROM graph_outbox ORDER BY id")


async def test_facts_and_entities_project_with_merge_only(env):
    priya = await env.knowledge.get_or_create_entity("Priya", "person", ["தங்கை"])
    await env.knowledge.apply_fact(predicate="sister_is", object="Priya", evidence=["t1"], canonical_key="s")
    writer = Recorder()
    projector = GraphProjector(env.db, writer)
    assert await projector.drain() == 2 and await projector.pending() == 0
    entity_call, fact_call = writer.calls
    assert "MERGE (e:Entity" in entity_call[0] and entity_call[1] == {"node_id": f"e{priya}", "name": "Priya", "type": "person", "aliases": ["தங்கை"]}
    assert "MERGE" in fact_call[0] and "CREATE" not in fact_call[0]
    assert fact_call[1]["subject_ref"] == "user" and fact_call[1]["object_ref"] == f"e{priya}" and fact_call[1]["predicate"] == "sister_is"


async def test_literal_objects_get_their_own_node(env):
    await env.knowledge.apply_fact(predicate="likes", object="biryani", evidence=["t1"], canonical_key="l")
    writer = Recorder()
    await GraphProjector(env.db, writer).drain()
    assert writer.calls[0][1]["object_ref"].startswith("lit") and writer.calls[0][1]["object_name"] == "biryani"


async def test_neo4j_down_accumulates_and_replay_keeps_order(env):
    writer = Recorder()
    writer.down = True
    projector = GraphProjector(env.db, writer)
    for name in ("a", "b", "c"):
        await env.knowledge.apply_fact(predicate="likes", object=name, evidence=["t"], canonical_key=name)
    assert await projector.drain() == 0
    rows = await outbox(env)
    assert len(rows) == 3 and all(r["done_at"] is None for r in rows)
    assert [r["attempts"] for r in rows] == [1, 0, 0]  # stops at the first failure, keeps order
    writer.down = False
    assert await projector.drain() == 3 and await projector.pending() == 0
    assert [c[1]["object_name"] for c in writer.calls] == ["a", "b", "c"]


async def test_superseded_fact_is_reprojected_closed_and_deletes_remove_the_edge(env):
    await env.knowledge.apply_fact(predicate="works_at", object="Acme", evidence=["t1"], canonical_key="w")
    await env.knowledge.apply_fact(predicate="works_at", object="Beta", evidence=["t2"], canonical_key="w")
    writer = Recorder()
    projector = GraphProjector(env.db, writer)
    await projector.drain()
    statuses = {c[1]["fact_id"]: c[1]["status"] for c in writer.calls}
    assert statuses == {1: "superseded", 2: "active"}  # each row is read fresh at delivery time
    await env.knowledge.delete_fact(2)
    writer.calls.clear()
    await projector.drain()
    assert writer.calls == [("MATCH ()-[r:FACT {fact_id: $row_id}]->() DELETE r", {"row_id": 2, "node_id": "e2"})]


async def test_a_late_replay_cannot_resurrect_a_deleted_fact(env):
    await env.knowledge.apply_fact(predicate="likes", object="x", evidence=["t"], canonical_key="x")
    await env.knowledge.delete_fact(1)  # outbox still holds the original upsert
    writer = Recorder()
    await GraphProjector(env.db, writer).drain()
    assert all("DELETE" in c[0] for c in writer.calls) and len(writer.calls) == 2


async def test_redelivery_is_idempotent(env):
    await env.knowledge.apply_fact(predicate="likes", object="x", evidence=["t"], canonical_key="x")
    writer = Recorder()
    projector = GraphProjector(env.db, writer)
    await projector.drain()
    await env.db.db.execute("UPDATE graph_outbox SET done_at = NULL")  # crash between delivery and the done mark
    await env.db.db.commit()
    await projector.drain()
    assert writer.calls[0] == writer.calls[1]  # identical MERGE with identical params


async def test_episodes_and_open_loops_project_and_close(env):
    await env.knowledge.add_episode(session_id=None, started_at="a", ended_at="b", summary="Talked", mood=None, lang="en",
                                    people=[], topics=[], evidence=["t"])
    loop = await env.knowledge.add_open_loop(text="exam", kind="event", due_at=None, entity_ids=[], source_turn_id="t")
    await env.knowledge.set_loop_status(loop, "closed")
    writer = Recorder()
    await GraphProjector(env.db, writer).drain()
    cyphers = [c[0] for c in writer.calls]
    assert any("Episode" in c for c in cyphers) and sum("OpenLoop" in c for c in cyphers) == 2
    assert writer.calls[-1][1]["status"] == "closed"


async def test_full_projection_wipes_then_replays_everything(env):
    await env.knowledge.apply_fact(predicate="likes", object="x", evidence=["t"], canonical_key="x")
    await env.knowledge.apply_fact(predicate="likes", object="gone", evidence=["t"], canonical_key="g")
    await env.knowledge.delete_fact(2)
    await env.knowledge.get_or_create_entity("Priya", "person")
    queued = await enqueue_full_projection(env.db)
    rows = await outbox(env)
    assert queued == len(rows) == 3 and rows[0]["op"] == "wipe"  # wipe, entity, the one live fact
    writer = Recorder()
    await GraphProjector(env.db, writer).drain()
    assert writer.calls[0][0] == "MATCH (n) DETACH DELETE n"


async def test_neo4j_writer_runs_statements_through_a_session():
    log = []

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return None

        async def run(self, cypher, **params):
            log.append((cypher, params))

    class Driver:
        def session(self, database):
            log.append(database)
            return Session()

    await Neo4jGraphWriter(Driver(), "lyra").run("MERGE (n)", {"a": 1})
    assert log == ["lyra", ("MERGE (n)", {"a": 1})]
