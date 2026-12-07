"""Tests for the human-like memory architecture seams."""

from backend.memory.extractor import ShadowMemoryExtractor


async def test_shadow_extractor_promotes_and_invalidates_temporal_facts(db):
    session_id = await db.create_session()
    extractor = ShadowMemoryExtractor(db)

    await extractor.extract_from_turn(
        session_id=session_id,
        user_text="I work at Acme. I want to sleep earlier. I love jazz.",
        assistant_text="Noted.",
    )
    await extractor.extract_from_turn(
        session_id=session_id,
        user_text="I work at Beta Labs now.",
        assistant_text="Understood.",
    )

    artifacts = await db.list_memory_artifacts(limit=20)
    active = await db.list_memory_artifacts(only_active=True, limit=20)

    employment = [item for item in artifacts if item["canonical_key"] == "fact:employment"]
    assert len(employment) == 2
    assert any(item["status"] == "superseded" for item in employment)
    assert any(item["content"] == "works at Beta Labs now" for item in active)



async def test_pipeline_records_structured_events(make_pipeline, db):
    pipeline = make_pipeline(memory_extractor=ShadowMemoryExtractor(db))
    await pipeline.set_session(None)

    await pipeline.handle_text("I work at Acme and I want to get better at focus.")
    assert pipeline._turn_task is not None
    await pipeline._turn_task

    events = await db.get_events(pipeline.session_id)
    event_types = [event["event_type"] for event in events]

    assert "session_created" in event_types
    assert "persona_selected" in event_types
    assert "turn_started" in event_types
    assert "user_transcript" in event_types
    assert "assistant_done" in event_types
    assert "state_transition" in event_types

    artifacts = await db.list_memory_artifacts(session_id=pipeline.session_id, limit=20)
    assert artifacts
