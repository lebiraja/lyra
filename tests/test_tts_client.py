"""Tests for backend.core.tts_client.TTSClient using httpx.MockTransport."""

import asyncio
from collections.abc import AsyncIterator

import httpx
import pytest

from backend.core.tts_client import (
    TTSCircuitOpenError,
    TTSClient,
    TTSServiceError,
    TTSTimeoutError,
)


class FakeBreaker:
    def __init__(self, allowed: bool = True) -> None:
        self.allowed = allowed
        self.successes = 0
        self.failures = 0

    def allow(self) -> bool:
        return self.allowed

    def record_success(self) -> None:
        self.successes += 1

    def record_failure(self) -> None:
        self.failures += 1


class AsyncByteStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes], delay_first_s: float = 0.0) -> None:
        self._chunks = chunks
        self._delay_first_s = delay_first_s

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for idx, ch in enumerate(self._chunks):
            if idx == 0 and self._delay_first_s > 0:
                await asyncio.sleep(self._delay_first_s)
            yield ch


async def test_synthesize_streams_pcm_and_records_meta_and_breaker():
    # Include an odd-byte split to verify PCM16 alignment
    stream = AsyncByteStream([b"\x01\x02\x03", b"\x04\x05\x06"])

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/synthesize"
        return httpx.Response(
            200,
            headers={"X-TTFA-ms": "142.5", "X-RTF": "0.35"},
            stream=stream,
        )

    breaker = FakeBreaker()
    client = TTSClient(
        transport=httpx.MockTransport(handler),
        breaker=breaker,
        first_chunk_timeout_s=1.0,
    )
    try:
        chunks = [c async for c in client.synthesize("Hello", "English", "happy", "lyra")]
        assert b"".join(chunks) == b"\x01\x02\x03\x04\x05\x06"
        assert all(len(c) % 2 == 0 for c in chunks)
        assert client.last_meta is not None
        assert client.last_meta.ttfa_ms == 142.5
        assert client.last_meta.rtf == 0.35
        assert breaker.successes == 1
        assert breaker.failures == 0
    finally:
        await client.aclose()


async def test_first_chunk_timeout_records_failure():
    stream = AsyncByteStream([b"\x01\x02"], delay_first_s=0.2)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=stream)

    breaker = FakeBreaker()
    client = TTSClient(
        transport=httpx.MockTransport(handler),
        breaker=breaker,
        first_chunk_timeout_s=0.05,
    )
    try:
        with pytest.raises(TTSTimeoutError):
            async for _ in client.synthesize("Hello"):
                pass
        assert breaker.failures == 1
    finally:
        await client.aclose()


async def test_http_500_raises_service_error_and_records_failure():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="unavailable")

    breaker = FakeBreaker()
    client = TTSClient(transport=httpx.MockTransport(handler), breaker=breaker)
    try:
        with pytest.raises(TTSServiceError):
            async for _ in client.synthesize("Hello"):
                pass
        assert breaker.failures == 1
    finally:
        await client.aclose()


async def test_breaker_open_short_circuits():
    called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, content=b"\x00\x00")

    breaker = FakeBreaker(allowed=False)
    client = TTSClient(transport=httpx.MockTransport(handler), breaker=breaker)
    try:
        with pytest.raises(TTSCircuitOpenError):
            async for _ in client.synthesize("Hello"):
                pass
        assert called is False
    finally:
        await client.aclose()
