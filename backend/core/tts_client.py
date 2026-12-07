"""Async streaming HTTP client for the Indic-Mio TTS service (port 8081)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any, Protocol, runtime_checkable

import httpx
from pydantic import BaseModel


@runtime_checkable
class CircuitBreakerProtocol(Protocol):
    """Duck-typed circuit breaker interface (integrator passes brain/resilience breaker)."""

    def allow(self) -> bool:
        ...

    def record_success(self) -> None:
        ...

    def record_failure(self) -> None:
        ...


class TTSError(Exception):
    """Base error for TTSClient."""


class TTSCircuitOpenError(TTSError):
    """Raised when the circuit breaker is open."""


class TTSTimeoutError(TTSError):
    """Raised when TTS first-chunk or stream timeout is exceeded."""


class TTSServiceError(TTSError):
    """Raised on HTTP 4xx/5xx or transport failure from tts_service."""


class TTSStreamMeta(BaseModel):
    """Latency/throughput metadata returned in TTS response headers."""

    ttfa_ms: float | None = None
    rtf: float | None = None


class TTSClient:
    """Async streaming HTTP client for `tts_service/` (PCM16 24 kHz)."""

    def __init__(
        self,
        base_url: str = "http://tts:8081",
        *,
        default_voice: str = "lyra",
        first_chunk_timeout_s: float = 1.5,
        total_timeout_s: float = 15.0,
        breaker: CircuitBreakerProtocol | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.default_voice = default_voice
        self.first_chunk_timeout_s = first_chunk_timeout_s
        self.total_timeout_s = total_timeout_s
        self.breaker = breaker
        self.last_meta: TTSStreamMeta | None = None
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            base_url=self.base_url,
            transport=transport,
            timeout=httpx.Timeout(total_timeout_s, connect=first_chunk_timeout_s),
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def health(self) -> dict[str, Any]:
        resp = await self._client.get("/health")
        resp.raise_for_status()
        return resp.json()

    async def voices(self) -> list[str]:
        resp = await self._client.get("/voices")
        resp.raise_for_status()
        return list(resp.json())

    async def synthesize(
        self,
        text: str,
        lang: str = "English",
        emotion: str | None = None,
        voice: str | None = None,
        *,
        turn_id: str = "",
        chunk_id: int = 0,
    ) -> AsyncIterator[bytes]:
        """Stream PCM16 24 kHz mono audio bytes from `POST /synthesize`."""
        if self.breaker is not None and not self.breaker.allow():
            raise TTSCircuitOpenError("TTS circuit breaker is open")

        payload: dict[str, Any] = {
            "text": text,
            "language": lang,
            "voice": voice or self.default_voice,
            "turn_id": turn_id,
            "chunk_id": chunk_id,
        }
        if emotion is not None:
            payload["emotion"] = emotion

        try:
            async with self._client.stream("POST", "/synthesize", json=payload) as resp:
                if resp.status_code >= 400:
                    body = await resp.aread()
                    if self.breaker is not None:
                        self.breaker.record_failure()
                    raise TTSServiceError(
                        f"TTS service returned {resp.status_code}: {body.decode(errors='replace')[:200]}"
                    )

                self.last_meta = TTSStreamMeta(
                    ttfa_ms=_parse_float_header(resp.headers.get("X-TTFA-ms")),
                    rtf=_parse_float_header(resp.headers.get("X-RTF")),
                )

                it = resp.aiter_bytes()
                carry = b""

                # Enforce first-chunk timeout on the first non-empty bytes
                first_chunk = b""
                try:
                    while not first_chunk:
                        first_chunk = await asyncio.wait_for(
                            anext(it), timeout=self.first_chunk_timeout_s
                        )
                except StopAsyncIteration:
                    if self.breaker is not None:
                        self.breaker.record_failure()
                    raise TTSServiceError("TTS stream ended with no audio bytes")
                except TimeoutError as exc:
                    if self.breaker is not None:
                        self.breaker.record_failure()
                    raise TTSTimeoutError(
                        f"TTS first chunk timed out after {self.first_chunk_timeout_s}s"
                    ) from exc

                data = carry + first_chunk
                even = len(data) - (len(data) % 2)
                carry = data[even:]
                if even > 0:
                    yield data[:even]

                async for chunk in it:
                    if not chunk:
                        continue
                    data = carry + chunk
                    even = len(data) - (len(data) % 2)
                    carry = data[even:]
                    if even > 0:
                        yield data[:even]

                if self.breaker is not None:
                    self.breaker.record_success()

        except (TTSCircuitOpenError, TTSTimeoutError, TTSServiceError):
            raise
        except httpx.TimeoutException as exc:
            if self.breaker is not None:
                self.breaker.record_failure()
            raise TTSTimeoutError(str(exc)) from exc
        except httpx.HTTPError as exc:
            if self.breaker is not None:
                self.breaker.record_failure()
            raise TTSServiceError(str(exc)) from exc


def _parse_float_header(val: str | None) -> float | None:
    if val is None:
        return None
    try:
        return float(val)
    except ValueError:
        return None
