from backend.core.brain.adapter import BrainLLM
from tests.fakes_brain import FakeBrain


async def _collect(llm, **kw):
    return "".join([d async for d in llm.stream_chat([{"role": "user", "content": "hi"}], **kw)])


async def test_plain_reply_passes_through_and_strips_mood_tag():
    brain = FakeBrain(chunks=["[mood:happy] Hey there", ", friend."])
    llm = BrainLLM(brain)
    assert await _collect(llm) == "Hey there, friend."
    assert llm.last_route == "reflex" and llm.last_mood == "happy"
    assert [c.mode for c in brain.calls] == ["reflex"]


async def test_think_tag_reissues_once_on_think_tier():
    brain = FakeBrain(scripted_replies=[["[think] let me"], ["Here is the considered answer."]])
    llm = BrainLLM(brain)
    assert await _collect(llm) == "Here is the considered answer."
    assert llm.last_route == "think"
    assert [c.mode for c in brain.calls] == ["reflex", "think"]


async def test_think_deadline_falls_back_to_short_reflex_answer():
    brain = FakeBrain(scripted_replies=[["[think] hmm"], ["Short answer."]], ttft_delay_s=0.0)
    brain.ttft_delay_s = 0.0
    llm = BrainLLM(brain, think_deadline_s=0.05)

    orig = brain.reply_stream
    calls = {"n": 0}

    async def slow_second(messages, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            import asyncio
            await asyncio.sleep(0.5)
        async for c in orig(messages, **kw):
            yield c

    brain.reply_stream = slow_second  # type: ignore[method-assign]
    out = await _collect(llm)
    assert out.endswith("Short answer.")


async def test_look_route_passes_scene_text_to_reissue():
    brain = FakeBrain(scripted_replies=[["[look] checking"], ["I see a mug."]])
    llm = BrainLLM(brain)

    async def on_route(route):
        assert route == "look"
        return "Scene: a mug on the desk."

    assert await _collect(llm, on_route=on_route) == "I see a mug."
    assert llm.last_route == "look"
    assert any("a mug on the desk" in m["content"] for m in brain.calls[1].messages)


async def test_at_most_one_reissue():
    brain = FakeBrain(scripted_replies=[["[think] a"], ["[think] again but fine"]])
    llm = BrainLLM(brain)
    out = await _collect(llm)
    assert "again but fine" in out
    assert len(brain.calls) == 2
