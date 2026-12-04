"""Egress safety tests (hybrid-poc.md §7)."""

import ast
import logging
from pathlib import Path
from types import SimpleNamespace

import aiosqlite
import httpx
import pytest
from pydantic import SecretStr

from backend.core.brain.base import BrainAuthError, BrainRefused, BrainUnavailable
from backend.core.brain.egress import EgressLog, EgressViolation, build_request
from backend.core.brain.openai_compat import OpenAICompatBrain

_OUTBOUND_HTTP_MODULES = frozenset({"httpx", "requests", "urllib.request", "aiohttp", "websockets"})
_ALLOWLIST_PREFIXES = (
    "core/brain/",
    "core/llm.py",
    "core/tts_client.py",  # talks only to the local tts service (docker network), no third party
    "memory/neo4j_store.py",
)


def _find_outbound_imports(py_file: Path) -> list[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in _OUTBOUND_HTTP_MODULES or alias.name.split(".")[0] in {
                    "httpx",
                    "requests",
                    "aiohttp",
                    "websockets",
                }:
                    found.append(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".")[0]
            if node.module in _OUTBOUND_HTTP_MODULES or top in {
                "httpx",
                "requests",
                "aiohttp",
                "websockets",
            }:
                found.append(node.module)
    return found


def test_only_allowlisted_modules_import_outbound_http() -> None:
    backend_dir = Path(__file__).resolve().parent.parent / "backend"
    violations: list[tuple[str, list[str]]] = []

    for py_file in sorted(backend_dir.rglob("*.py")):
        rel = py_file.relative_to(backend_dir).as_posix()
        if any(rel == prefix or rel.startswith(prefix) for prefix in _ALLOWLIST_PREFIXES):
            continue
        imports = _find_outbound_imports(py_file)
        if imports:
            violations.append((rel, imports))

    assert violations == [], f"Unexpected outbound HTTP imports outside allow-list: {violations}"


@pytest.mark.asyncio
async def test_no_binary_media_or_embeddings_reach_transport() -> None:
    transport_called = False

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal transport_called
        transport_called = True
        return httpx.Response(200)

    settings = SimpleNamespace(
        BRAIN_BASE_URL="https://api.example.com/v1",
        BRAIN_API_KEY=SecretStr("sk-test"),
        BRAIN_MODEL_REPLY="gemini-2.5-flash-lite",
        BRAIN_ENABLED=True,
        BRAIN_DAILY_USD_CAP=5.0,
        BRAIN_TTFT_TIMEOUT_S=1.0,
        BRAIN_STALL_TIMEOUT_S=1.0,
    )
    brain = OpenAICompatBrain(settings=settings, transport=httpx.MockTransport(handler))

    bad_payloads = [
        [{"role": "user", "content": b"\xff\xd8\xff\xe0JFIF"}],
        [{"role": "user", "content": bytearray(b"RIFF\x00\x00\x00\x00WAVE")}],
        [{"role": "user", "content": "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQAAAQABAAD"}],
        [{"role": "user", "content": "data:audio/wav;base64,UklGRiQAAABXQVZFZm10"}],
        [{"role": "user", "content": [{"type": "input_audio", "input_audio": {"data": "abc"}}]}],
        [{"role": "user", "content": ", ".join(f"{0.001 * i:.5f}" for i in range(64))}],
    ]

    for msgs in bad_payloads:
        with pytest.raises(EgressViolation):
            async for _ in brain.reply_stream(msgs):
                pass
        assert transport_called is False

    with pytest.raises(EgressViolation):
        build_request(
            [{"role": "user", "content": "ok"}],
            model="m",
            extra={"vec": [0.123] * 384},
        )


@pytest.mark.asyncio
async def test_api_key_never_leaks_in_logs_exceptions_repr_or_egress_table(
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret = "sk-lyra-sentinel-key-do-not-leak-12345"
    caplog.set_level(logging.DEBUG)

    settings = SimpleNamespace(
        BRAIN_BASE_URL="https://api.example.com/v1",
        BRAIN_API_KEY=SecretStr(secret),
        BRAIN_MODEL_REPLY="gemini-2.5-flash-lite",
        BRAIN_ENABLED=True,
        BRAIN_DAILY_USD_CAP=5.0,
        BRAIN_TTFT_TIMEOUT_S=1.0,
        BRAIN_STALL_TIMEOUT_S=1.0,
        BRAIN_PRICE_IN_PER_MTOK=0.15,
        BRAIN_PRICE_OUT_PER_MTOK=0.60,
    )

    def handler_400(_: httpx.Request) -> httpx.Response:
        return httpx.Response(400, text=f"Invalid request with key {secret}")

    def handler_401(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text=f"Unauthorized: {secret}")

    def handler_transport_err(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"Failed connecting with {secret}", request=request)

    async with aiosqlite.connect(":memory:") as conn:
        log = EgressLog(conn)

        for handler, expected_exc in [
            (handler_400, BrainRefused),
            (handler_401, BrainAuthError),
            (handler_transport_err, BrainUnavailable),
        ]:
            brain = OpenAICompatBrain(
                settings=settings,
                egress_log=log,
                transport=httpx.MockTransport(handler),
            )
            assert secret not in repr(brain)
            with pytest.raises(expected_exc) as exc_info:
                async for _ in brain.reply_stream([{"role": "user", "content": "hi"}], turn_id="t1"):
                    pass
            assert secret not in str(exc_info.value)

        rows = await log.recent(20)
        assert len(rows) == 3
        for row in rows:
            for val in row.values():
                assert secret not in str(val)

    assert secret not in caplog.text
