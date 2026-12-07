"""Tests for tests/fakes_brain.py."""

import pytest

from backend.core.brain.base import BrainClient, BrainRefused, BrainUnavailable
from tests.fakes_brain import FakeBrain


@pytest.mark.asyncio
async def test_fake_brain_protocol_and_scripted_calls() -> None:
    fake = FakeBrain(
        scripted_replies=[
            ["[think]", " thinking"],
            BrainUnavailable("outage"),
        ],
        ttft_delay_s=0.01,
    )
    assert isinstance(fake, BrainClient)
    assert await fake.health() is True

    out1 = [c async for c in fake.reply_stream([{"role": "user", "content": "hi"}], mode="reflex", turn_id="t1")]
    assert "".join(out1) == "[think] thinking"

    with pytest.raises(BrainUnavailable):
        async for _ in fake.reply_stream([{"role": "user", "content": "hi2"}], turn_id="t2"):
            pass

    res = await fake.utility_json([{"role": "user", "content": "extract"}], schema={"type": "object"})
    assert res == {"ok": True}
    assert len(fake.calls) == 3
    assert fake.calls[0].turn_id == "t1"
    assert fake.calls[2].kind == "utility_json"


@pytest.mark.asyncio
async def test_fake_brain_refusal() -> None:
    fake = FakeBrain(refuse=True)
    with pytest.raises(BrainRefused):
        async for _ in fake.reply_stream([{"role": "user", "content": "hi"}]):
            pass
