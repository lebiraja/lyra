"""Pipeline integration with the v4 pieces: BrainLLM routes, HearStage, HybridTTS, typed errors."""

import asyncio

import numpy as np

from backend.core.brain.adapter import BrainLLM
from backend.core.brain.base import BrainUnavailable
from backend.core.hear import HearResult
from backend.core.pcm import PcmValidator
from backend.core.tts_hybrid import HybridTTS
from tests.conftest import FakeTTS
from tests.fakes_brain import FakeBrain


async def _wait(pipeline):
    for _ in range(300):
        if pipeline._turn_task is None or pipeline._turn_task.done():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("turn did not finish")


async def test_think_route_emits_route_event_and_done_route(make_pipeline, collector):
    brain = FakeBrain(scripted_replies=[["[think] hm"], ["Take the offer, honestly."]])
    pipeline = make_pipeline(llm=BrainLLM(brain))
    await pipeline.set_session(None)
    await pipeline.handle_text("should I take the job?")
    await _wait(pipeline)
    assert [m["mode"] for m in collector.events("route")] == ["think"]
    done = collector.events("assistant_done")[0]
    assert done["route"] == "think" and done["turn_id"] == pipeline.turn_id


async def test_look_route_uses_scene_text(make_pipeline, collector):
    brain = FakeBrain(scripted_replies=[["[look] sec"], ["I see a mug."]])
    pipeline = make_pipeline(llm=BrainLLM(brain))
    await pipeline.set_session(None)

    async def on_look():
        return "Scene: a mug on the desk."

    pipeline.on_look = on_look
    await pipeline.handle_text("what's on my desk?")
    await _wait(pipeline)
    assert collector.events("request_keyframe")[0]["reason"] == "look"
    assert any("mug on the desk" in m["content"] for m in brain.calls[1].messages)


async def test_brain_outage_sends_typed_error_and_recovers(make_pipeline, collector):
    brain = FakeBrain(error=BrainUnavailable("down"))
    pipeline = make_pipeline(llm=BrainLLM(brain))
    await pipeline.set_session(None)
    await pipeline.handle_text("hello")
    await _wait(pipeline)
    err = collector.events("error")[0]
    assert err["code"] == "llm_unavailable" and err["retryable"] is True
    assert collector.json[-1] == {"type": "state", "state": "listening"}


class AsyncHear:
    def __init__(self, text: str, dropped: bool = False):
        self.text, self.dropped = text, dropped

    async def transcribe(self, pcm):
        return HearResult(text="" if self.dropped else self.text, language="en", ratio=0.0, confidence=0.9,
                          engine="fake", dropped=self.dropped, drop_reason="silence" if self.dropped else None)


async def test_async_hear_stage_feeds_the_turn(make_pipeline, collector, db):
    pipeline = make_pipeline(stt=AsyncHear("good morning"))
    await pipeline.set_session(None)
    pipeline._start_turn(audio=np.zeros(16000, dtype=np.float32))
    await _wait(pipeline)
    assert collector.events("user_transcript")[0]["text"] == "good morning"
    assert collector.events("user_transcript")[0]["turn_id"]


async def test_dropped_transcript_is_silent(make_pipeline, collector):
    pipeline = make_pipeline(stt=AsyncHear("thanks for watching", dropped=True))
    await pipeline.set_session(None)
    pipeline._start_turn(audio=np.zeros(16000, dtype=np.float32))
    await _wait(pipeline)
    assert not collector.events("user_transcript") and not collector.events("assistant_done")


class DeadClient:
    breaker = None

    async def synthesize(self, *a, **k):
        from backend.core.tts_client import TTSServiceError
        raise TTSServiceError("down")
        yield b""  # pragma: no cover


async def test_hybrid_tts_text_mode_signals_once():
    seen: list[str] = []
    tts = HybridTTS(DeadClient(), fallback="text", on_degraded=seen.append, validator=PcmValidator())
    assert await tts.synthesize_async("hello there", "en") == b""
    assert await tts.synthesize_async("again", "en") == b""
    assert seen == ["tts_unavailable"]


async def test_hybrid_tts_optin_fallback_uses_local_router():
    tts = HybridTTS(DeadClient(), router=FakeTTS(), fallback="kokoro_piper")
    assert await tts.synthesize_async("hello there", "en") != b""
