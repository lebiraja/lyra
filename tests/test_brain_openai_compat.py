"""Tests for OpenAICompatBrain, LocalLlamaBrain, and make_brain using httpx.MockTransport."""

import asyncio
import json
from types import SimpleNamespace

import aiosqlite
import httpx
import pytest
from pydantic import SecretStr

from backend.core.brain.base import (
    BrainAuthError,
    BrainClient,
    BrainDisabled,
    BrainRateLimited,
    BrainRefused,
    BrainTimeout,
    BrainUnavailable,
    SpendCapReached,
)
from backend.core.brain.egress import EgressLog
from backend.core.brain.factory import make_brain
from backend.core.brain.local_llama import LocalLlamaBrain
from backend.core.brain.openai_compat import OpenAICompatBrain
from backend.core.llm import LLMClient
from backend.core.resilience import CircuitBreaker


def _make_settings(**overrides) -> SimpleNamespace:
    defaults = dict(
        BRAIN_PROVIDER="openai_compat",
        BRAIN_BASE_URL="https://api.example.com/v1",
        BRAIN_API_KEY=SecretStr("sk-test-secret-key-999"),
        BRAIN_MODEL_REPLY="gemini-2.5-flash-lite",
        BRAIN_MODEL_THINK="gemini-2.5-pro",
        BRAIN_MODEL_UTIL="gemini-2.5-flash-lite",
        BRAIN_ENABLED=True,
        BRAIN_DAILY_USD_CAP=5.0,
        BRAIN_TTFT_TIMEOUT_S=0.5,
        BRAIN_STALL_TIMEOUT_S=0.5,
        BRAIN_PRICE_IN_PER_MTOK=0.15,
        BRAIN_PRICE_OUT_PER_MTOK=0.60,
        LLM_BASE_URL="http://localhost:2380/v1",
        LLM_MODEL="qwen3-4b-instruct-2507",
        LLM_MAX_TOKENS=400,
        LLM_TEMPERATURE=0.7,
    )
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def _sse_body(*chunks: dict) -> bytes:
    lines = [f"data: {json.dumps(c)}\n\n" for c in chunks]
    lines.append("data: [DONE]\n\n")
    return "".join(lines).encode("utf-8")


@pytest.mark.asyncio
async def test_openai_compat_streaming_and_mode_routing_and_egress_log() -> None:
    seen_requests: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_requests.append((request.headers.get("authorization", ""), body))
        payload = _sse_body(
            {"choices": [{"delta": {"content": "Hello "}}]},
            {
                "choices": [{"delta": {"content": "friend!"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 10},
            },
        )
        return httpx.Response(200, content=payload, headers={"content-type": "text/event-stream"})

    async with aiosqlite.connect(":memory:") as conn:
        log = EgressLog(conn)
        brain = make_brain(
            _make_settings(),
            egress_log=log,
            transport=httpx.MockTransport(handler),
        )
        assert isinstance(brain, BrainClient)

        chunks = [
            c
            async for c in brain.reply_stream(
                [{"role": "user", "content": "hi"}],
                mode="think",
                max_tokens=150,
                turn_id="turn-42",
                purpose="reply",
            )
        ]
        assert "".join(chunks) == "Hello friend!"
        assert seen_requests[0][0] == "Bearer sk-test-secret-key-999"
        assert seen_requests[0][1]["model"] == "gemini-2.5-pro"

        rows = await log.recent(10)
        assert len(rows) == 1
        assert rows[0]["turn_id"] == "turn-42"
        assert rows[0]["model"] == "gemini-2.5-pro"
        assert rows[0]["tokens_in"] == 100
        assert rows[0]["tokens_out"] == 10
        assert "sk-test-secret-key-999" not in repr(brain)


@pytest.mark.asyncio
async def test_openai_compat_error_mappings_and_breaker() -> None:
    def auth_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "bad key"})

    brain = OpenAICompatBrain(
        settings=_make_settings(),
        transport=httpx.MockTransport(auth_handler),
    )
    with pytest.raises(BrainAuthError):
        async for _ in brain.reply_stream([{"role": "user", "content": "hi"}]):
            pass
    # Auth error does not trip the outage breaker
    assert brain.breaker.state == "closed"

    def rate_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "15"}, json={"error": "slow down"})

    brain_rl = OpenAICompatBrain(
        settings=_make_settings(),
        transport=httpx.MockTransport(rate_handler),
    )
    with pytest.raises(BrainRateLimited) as exc_info:
        async for _ in brain_rl.reply_stream([{"role": "user", "content": "hi"}]):
            pass
    assert exc_info.value.retry_after_s == 15.0

    def err500_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="down")

    cb = CircuitBreaker("brain", failures=2, window_s=60.0, open_s=30.0)
    brain_500 = OpenAICompatBrain(
        settings=_make_settings(),
        breaker=cb,
        transport=httpx.MockTransport(err500_handler),
    )
    for _ in range(2):
        with pytest.raises(BrainUnavailable):
            async for _ in brain_500.reply_stream([{"role": "user", "content": "hi"}]):
                pass
    assert cb.state == "open"
    with pytest.raises(BrainUnavailable):
        async for _ in brain_500.reply_stream([{"role": "user", "content": "hi"}]):
            pass


@pytest.mark.asyncio
async def test_openai_compat_refusal_and_empty_stream() -> None:
    def refusal_handler(_: httpx.Request) -> httpx.Response:
        payload = _sse_body({"choices": [{"delta": {}, "finish_reason": "content_filter"}]})
        return httpx.Response(200, content=payload)

    brain = OpenAICompatBrain(
        settings=_make_settings(),
        transport=httpx.MockTransport(refusal_handler),
    )
    with pytest.raises(BrainRefused):
        async for _ in brain.reply_stream([{"role": "user", "content": "hi"}]):
            pass


@pytest.mark.asyncio
async def test_openai_compat_ttft_timeout() -> None:
    class SlowStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            await asyncio.sleep(0.3)
            yield b"data: [DONE]\n\n"

    def slow_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=SlowStream())

    brain = OpenAICompatBrain(
        settings=_make_settings(BRAIN_TTFT_TIMEOUT_S=0.05),
        transport=httpx.MockTransport(slow_handler),
    )
    with pytest.raises(BrainTimeout):
        async for _ in brain.reply_stream([{"role": "user", "content": "hi"}]):
            pass


@pytest.mark.asyncio
async def test_openai_compat_utility_json_with_repair_retry() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        content = "{bad json" if calls == 1 else '{"facts": [{"subject": "user"}]}'
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 10},
            },
        )

    async with aiosqlite.connect(":memory:") as conn:
        log = EgressLog(conn)
        brain = OpenAICompatBrain(
            settings=_make_settings(),
            egress_log=log,
            transport=httpx.MockTransport(handler),
        )
        result = await brain.utility_json(
            [{"role": "user", "content": "extract"}],
            schema={"type": "object"},
            purpose="extract",
        )
        assert result == {"facts": [{"subject": "user"}]}
        assert calls == 2
        assert len(await log.recent(10)) == 2


@pytest.mark.asyncio
async def test_openai_compat_health_and_kill_switch_and_spend_cap() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": []})
        return httpx.Response(404)

    brain_ok = OpenAICompatBrain(
        settings=_make_settings(),
        transport=httpx.MockTransport(handler),
    )
    assert await brain_ok.health() is True

    brain_off = OpenAICompatBrain(
        settings=_make_settings(BRAIN_ENABLED=False),
        transport=httpx.MockTransport(handler),
    )
    assert await brain_off.health() is False
    with pytest.raises(BrainDisabled):
        async for _ in brain_off.reply_stream([{"role": "user", "content": "hi"}]):
            pass

    brain_capped = OpenAICompatBrain(
        settings=_make_settings(BRAIN_DAILY_USD_CAP=0.0),
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(SpendCapReached):
        async for _ in brain_capped.reply_stream([{"role": "user", "content": "hi"}]):
            pass
    assert brain_capped.breaker.state == "open"


@pytest.mark.asyncio
async def test_local_llama_adapter_and_factory() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/health"):
            return httpx.Response(200)
        payload = _sse_body({"choices": [{"delta": {"content": "Local hi"}}]})
        return httpx.Response(200, content=payload)

    llm = LLMClient("http://localhost:2380/v1", "qwen3-4b", 400, 0.7)
    llm.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    local_brain = LocalLlamaBrain(llm)
    assert isinstance(local_brain, BrainClient)
    assert await local_brain.health() is True
    out = [c async for c in local_brain.reply_stream([{"role": "user", "content": "hi"}], mode="think")]
    assert "".join(out) == "Local hi"
    await local_brain.close()

    # Factory checks
    b_local = make_brain(_make_settings(BRAIN_PROVIDER="local_llama"))
    assert isinstance(b_local, LocalLlamaBrain)

    with pytest.raises(NotImplementedError):
        make_brain(_make_settings(BRAIN_PROVIDER="anthropic"))
