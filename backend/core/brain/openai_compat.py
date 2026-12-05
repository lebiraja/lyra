"""OpenAI-compatible BrainClient provider (e.g., Gemini OpenAI endpoint)."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any

import httpx

from backend.core.brain.base import (
    BrainAuthError,
    BrainCapabilities,
    BrainMessage,
    BrainMode,
    BrainRateLimited,
    BrainRefused,
    BrainTimeout,
    BrainUnavailable,
)
from backend.core.brain.egress import (
    EgressLog,
    SpendTracker,
    build_request,
    check_enabled,
    get_api_key,
    redact_secret,
)
from backend.core.resilience import CircuitBreaker, Deadline, DeadlineExceeded

logger = logging.getLogger(__name__)


def _parse_retry_after(headers: httpx.Headers) -> float | None:
    raw = headers.get("retry-after")
    if not raw:
        return None
    try:
        return max(0.0, float(raw.strip()))
    except ValueError:
        return None


def _raise_for_http_status(response: httpx.Response, api_key: str) -> None:
    status = response.status_code
    if 200 <= status < 300:
        return
    if status in (401, 403):
        raise BrainAuthError(f"Brain provider rejected credentials (HTTP {status})")
    if status == 429:
        retry_after = _parse_retry_after(response.headers)
        raise BrainRateLimited(
            f"Brain provider rate limited (HTTP 429, retry_after={retry_after})",
            retry_after_s=retry_after,
        )
    if status >= 500:
        raise BrainUnavailable(f"Brain provider server error (HTTP {status})")
    detail = redact_secret(response.text[:200], api_key)
    raise BrainRefused(f"Brain provider rejected request (HTTP {status}): {detail}")


class OpenAICompatBrain:
    """Streaming and JSON-utility BrainClient using an OpenAI-compatible HTTP API."""

    def __init__(
        self,
        *,
        settings: Any,
        egress_log: EgressLog | None = None,
        spend_tracker: SpendTracker | None = None,
        breaker: CircuitBreaker | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._egress_log = egress_log
        self._spend_tracker = spend_tracker or SpendTracker.from_settings(settings)
        self._breaker = breaker or CircuitBreaker("brain", failures=3, window_s=60.0, open_s=30.0)
        self._base_url = str(getattr(settings, "BRAIN_BASE_URL", "")).rstrip("/")
        self._ttft_timeout_s = float(getattr(settings, "BRAIN_TTFT_TIMEOUT_S", 3.0))
        self._stall_timeout_s = float(getattr(settings, "BRAIN_STALL_TIMEOUT_S", 4.0))
        self._util_timeout_s = float(getattr(settings, "BRAIN_UTIL_TIMEOUT_S", 25.0))  # background JSON jobs, not voice turns
        self._provider_name = "openai_compat"
        self._capabilities = BrainCapabilities(
            audio_in=False,
            image_in=False,
            extended_thinking=bool(getattr(settings, "BRAIN_MODEL_THINK", "")),
            prompt_cache=True,
        )
        if client is not None:
            self._client = client
            self._owns_client = False
        else:
            self._client = httpx.AsyncClient(
                transport=transport,
                timeout=httpx.Timeout(60.0, connect=10.0),
            )
            self._owns_client = True

    def __repr__(self) -> str:
        return f"OpenAICompatBrain(base_url={self._base_url!r}, state={self._breaker.state!r})"

    @property
    def capabilities(self) -> BrainCapabilities:
        return self._capabilities

    @property
    def breaker(self) -> CircuitBreaker:
        return self._breaker

    def _model_for_mode(self, mode: BrainMode) -> str:
        if mode == "think":
            m = str(getattr(self._settings, "BRAIN_MODEL_THINK", "") or "")
            if m:
                return m
        elif mode == "util":
            m = str(getattr(self._settings, "BRAIN_MODEL_UTIL", "") or "")
            if m:
                return m
        reply_model = str(getattr(self._settings, "BRAIN_MODEL_REPLY", "") or "")
        if reply_model:
            return reply_model
        raise BrainUnavailable("No brain model configured for mode=" + mode)

    def _headers(self, api_key: str) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        return headers

    async def _preflight(self) -> str:
        check_enabled(self._settings)
        try:
            await self._spend_tracker.check_cap(self._egress_log)
        except Exception:
            self._breaker.force_open("spend_cap")
            raise
        if not self._breaker.allow_request():
            raise BrainUnavailable(f"Brain circuit breaker is {self._breaker.state}")
        return get_api_key(self._settings)

    async def _log_egress(
        self,
        *,
        turn_id: str,
        purpose: str,
        model: str,
        bytes_out: int,
        tokens_in: int,
        tokens_out: int,
        body_sha256: str,
    ) -> None:
        cost = self._spend_tracker.estimate_cost(tokens_in, tokens_out, model=model)
        self._spend_tracker.add_spend(cost)
        if self._egress_log is not None:
            await self._egress_log.record(
                turn_id=turn_id,
                purpose=purpose,
                provider=self._provider_name,
                model=model,
                bytes_out=bytes_out,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                cost_estimate=cost,
                body_sha256=body_sha256,
            )

    async def reply_stream(
        self,
        messages: Sequence[BrainMessage | Mapping[str, Any]],
        *,
        mode: BrainMode = "reflex",
        max_tokens: int | None = None,
        turn_id: str = "",
        purpose: str = "reply",
    ) -> AsyncIterator[str]:
        api_key = await self._preflight()
        model = self._model_for_mode(mode)
        built = build_request(
            messages,
            model=model,
            max_tokens=max_tokens,
            stream=True,
            extra={"stream_options": {"include_usage": True}},
        )

        tokens_in = 0
        tokens_out = 0
        emitted_any = False
        refusal_seen = False
        url = f"{self._base_url}/chat/completions"

        try:
            async with self._client.stream(
                "POST",
                url,
                content=built.body_bytes,
                headers=self._headers(api_key),
            ) as response:
                _raise_for_http_status(response, api_key)

                lines_iter = response.aiter_lines().__aiter__()
                first_token_pending = True

                while True:
                    timeout_s = self._ttft_timeout_s if first_token_pending else self._stall_timeout_s
                    stage = "ttft" if first_token_pending else "stall"
                    try:
                        async with Deadline(timeout_s, stage=stage):
                            line = await lines_iter.__anext__()
                    except StopAsyncIteration:
                        break
                    except DeadlineExceeded as exc:
                        raise BrainTimeout(str(exc)) from exc

                    if not line.startswith("data: "):
                        continue
                    data = line[len("data: ") :].strip()
                    if data == "[DONE]":
                        break
                    if not data:
                        continue

                    chunk = json.loads(data)
                    usage = chunk.get("usage")
                    if isinstance(usage, Mapping):
                        tokens_in = int(usage.get("prompt_tokens", tokens_in) or 0)
                        tokens_out = int(usage.get("completion_tokens", tokens_out) or 0)

                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    choice = choices[0]
                    finish_reason = choice.get("finish_reason")
                    if finish_reason in ("content_filter", "refusal"):
                        refusal_seen = True

                    delta = choice.get("delta") or {}
                    if delta.get("refusal"):
                        refusal_seen = True
                    content = delta.get("content")
                    if content:
                        first_token_pending = False
                        emitted_any = True
                        yield content

            if refusal_seen or not emitted_any:
                raise BrainRefused("Brain provider returned empty output or refusal")

            self._breaker.record_success()
        except BrainAuthError:
            # Auth errors are configuration issues, not transient outages
            raise
        except BrainRefused:
            self._breaker.record_success()
            raise
        except (BrainUnavailable, BrainTimeout, BrainRateLimited) as exc:
            self._breaker.record_failure(redact_secret(str(exc), api_key))
            raise
        except httpx.TimeoutException as exc:
            msg = redact_secret(str(exc), api_key)
            self._breaker.record_failure(msg)
            raise BrainTimeout(f"Brain request timed out: {msg}") from exc
        except httpx.HTTPError as exc:
            msg = redact_secret(str(exc), api_key)
            self._breaker.record_failure(msg)
            raise BrainUnavailable(f"Brain transport error: {msg}") from exc
        except asyncio.CancelledError:
            if self._breaker.state == "half_open":
                self._breaker._probe_in_flight = False
            raise
        finally:
            await self._log_egress(
                turn_id=turn_id,
                purpose=purpose,
                model=model,
                bytes_out=built.bytes_out,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                body_sha256=built.body_sha256,
            )

    async def _post_json(
        self,
        messages: Sequence[BrainMessage | Mapping[str, Any]],
        *,
        model: str,
        response_format: Mapping[str, Any],
        purpose: str,
        api_key: str,
    ) -> str:
        built = build_request(
            messages,
            model=model,
            stream=False,
            response_format=response_format,
        )
        tokens_in = 0
        tokens_out = 0
        url = f"{self._base_url}/chat/completions"

        try:
            async with Deadline(self._util_timeout_s, stage="utility_json"):
                response = await self._client.post(
                    url,
                    content=built.body_bytes,
                    headers=self._headers(api_key),
                )
            _raise_for_http_status(response, api_key)
            data = response.json()
            usage = data.get("usage")
            if isinstance(usage, Mapping):
                tokens_in = int(usage.get("prompt_tokens", 0) or 0)
                tokens_out = int(usage.get("completion_tokens", 0) or 0)
            choices = data.get("choices") or []
            if not choices:
                raise BrainRefused("Empty choices from brain provider")
            choice = choices[0]
            if choice.get("finish_reason") in ("content_filter", "refusal"):
                raise BrainRefused("Brain provider refused utility_json request")
            msg = choice.get("message") or {}
            if msg.get("refusal"):
                raise BrainRefused("Brain provider refused utility_json request")
            text = msg.get("content") or ""
            if not text.strip():
                raise BrainRefused("Empty content from brain provider")
            self._breaker.record_success()
            return text
        except DeadlineExceeded as exc:
            self._breaker.record_failure(str(exc))
            raise BrainTimeout(str(exc)) from exc
        except BrainAuthError:
            raise
        except BrainRefused:
            self._breaker.record_success()
            raise
        except (BrainUnavailable, BrainTimeout, BrainRateLimited) as exc:
            self._breaker.record_failure(redact_secret(str(exc), api_key))
            raise
        except httpx.TimeoutException as exc:
            msg = redact_secret(str(exc), api_key)
            self._breaker.record_failure(msg)
            raise BrainTimeout(f"Brain utility_json timed out: {msg}") from exc
        except httpx.HTTPError as exc:
            msg = redact_secret(str(exc), api_key)
            self._breaker.record_failure(msg)
            raise BrainUnavailable(f"Brain utility_json transport error: {msg}") from exc
        finally:
            await self._log_egress(
                turn_id="",
                purpose=purpose,
                model=model,
                bytes_out=built.bytes_out,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                body_sha256=built.body_sha256,
            )

    async def utility_json(
        self,
        messages: Sequence[BrainMessage | Mapping[str, Any]],
        schema: dict[str, Any],
        *,
        purpose: str = "util",
    ) -> dict[str, Any]:
        api_key = await self._preflight()
        model = self._model_for_mode("util")
        response_format: dict[str, Any]
        if schema:
            response_format = {
                "type": "json_schema",
                "json_schema": {"name": purpose, "schema": schema},
            }
        else:
            response_format = {"type": "json_object"}

        raw = await self._post_json(
            messages,
            model=model,
            response_format=response_format,
            purpose=purpose,
            api_key=api_key,
        )
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

        # One repair retry (E19)
        repair_messages = [
            *messages,
            {"role": "assistant", "content": raw},
            {
                "role": "user",
                "content": "Your previous output was not valid JSON matching the schema. Return only a valid JSON object.",
            },
        ]
        repaired = await self._post_json(
            repair_messages,
            model=model,
            response_format=response_format,
            purpose=f"{purpose}_repair",
            api_key=api_key,
        )
        try:
            parsed2 = json.loads(repaired)
            if isinstance(parsed2, dict):
                return parsed2
        except json.JSONDecodeError as exc:
            raise BrainRefused("Brain returned invalid JSON after repair retry") from exc
        raise BrainRefused("Brain returned non-object JSON after repair retry")

    async def health(self) -> bool:
        if not bool(getattr(self._settings, "BRAIN_ENABLED", True)):
            return False
        if self._breaker.state == "open":
            return False
        api_key = get_api_key(self._settings)
        try:
            r = await self._client.get(
                f"{self._base_url}/models",
                headers=self._headers(api_key),
                timeout=3.0,
            )
            return r.status_code == 200
        except httpx.HTTPError:
            return False

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()
