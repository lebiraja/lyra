"""Egress guard, request builder, SQLite egress log, and spend tracker (hybrid-poc.md §7)."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from typing import Any

import aiosqlite
from pydantic import BaseModel, ConfigDict, SecretStr

from backend.core.brain.base import BrainDisabled, BrainError, BrainMessage, SpendCapReached

_ALLOWED_ROLES = frozenset({"system", "user", "assistant"})
_FORBIDDEN_MULTIMODAL_KEYS = frozenset(
    {"image_url", "input_audio", "inline_data", "audio", "image"}
)
_FORBIDDEN_PART_TYPES = frozenset({"image_url", "image", "input_audio", "audio"})

_DATA_URI_RE = re.compile(
    r"data:(?:image|audio|video|application/octet-stream)/[a-zA-Z0-9.+_-]+;base64,",
    re.IGNORECASE,
)
# Base64 magic prefixes for JPEG (/9j/), PNG (iVBORw0KGgo), GIF (R0lGOD), RIFF/WebP (UklGR)
_B64_BINARY_BLOB_RE = re.compile(
    r"(?:^|[^A-Za-z0-9+/=])(?:/9j/|iVBORw0KGgo|R0lGOD|UklGR)[A-Za-z0-9+/=]{60,}"
)
# Long float vector literal (16+ floats with decimal points separated by commas/spaces)
_FLOAT_VECTOR_TEXT_RE = re.compile(
    r"(?:-?\d+\.\d+(?:[eE][+-]?\d+)?\s*,\s*){15,}-?\d+\.\d+(?:[eE][+-]?\d+)?"
)


class EgressViolation(BrainError, ValueError):
    """Raised when a payload violates text-only egress rules."""


class BuiltRequest(BaseModel):
    """Validated, text-only request ready for outbound transmission."""

    model_config = ConfigDict(frozen=True)

    payload: dict[str, Any]
    body_bytes: bytes
    body_sha256: str
    bytes_out: int


def _validate_text_string(value: str, path: str) -> None:
    if _DATA_URI_RE.search(value):
        raise EgressViolation(f"Forbidden binary/media data URI at {path}")
    if _B64_BINARY_BLOB_RE.search(value):
        raise EgressViolation(f"Forbidden base64-encoded binary blob at {path}")
    if _FLOAT_VECTOR_TEXT_RE.search(value):
        raise EgressViolation(f"Forbidden float embedding vector at {path}")


def _validate_no_binary_or_vectors(obj: Any, path: str = "root") -> None:
    if isinstance(obj, (bytes, bytearray, memoryview)):
        raise EgressViolation(f"Forbidden binary type {type(obj).__name__} at {path}")
    if isinstance(obj, str):
        _validate_text_string(obj, path)
        return
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if not isinstance(k, str):
                raise EgressViolation(f"Non-string key at {path}")
            if k in _FORBIDDEN_MULTIMODAL_KEYS:
                raise EgressViolation(f"Forbidden multimodal key '{k}' at {path}")
            if k == "type" and isinstance(v, str) and v in _FORBIDDEN_PART_TYPES:
                raise EgressViolation(f"Forbidden multimodal part type '{v}' at {path}")
            _validate_no_binary_or_vectors(v, f"{path}.{k}")
        return
    if isinstance(obj, (list, tuple)):
        if len(obj) >= 16 and all(
            isinstance(x, (int, float)) and not isinstance(x, bool) for x in obj
        ):
            raise EgressViolation(f"Forbidden numeric vector (len={len(obj)}) at {path}")
        for idx, item in enumerate(obj):
            _validate_no_binary_or_vectors(item, f"{path}[{idx}]")
        return


def _normalize_message(msg: BrainMessage | Mapping[str, Any], idx: int) -> dict[str, str]:
    if isinstance(msg, BrainMessage):
        _validate_text_string(msg.content, f"messages[{idx}].content")
        return {"role": msg.role, "content": msg.content}

    if not isinstance(msg, Mapping):
        raise EgressViolation(f"Message at index {idx} must be BrainMessage or mapping")

    extra_keys = set(msg.keys()) - {"role", "content"}
    if extra_keys:
        raise EgressViolation(
            f"Forbidden keys {sorted(extra_keys)} in messages[{idx}]; only role and content allowed"
        )

    role = msg.get("role")
    content = msg.get("content")
    if role not in _ALLOWED_ROLES:
        raise EgressViolation(f"Invalid role {role!r} at messages[{idx}]")
    if not isinstance(content, str):
        raise EgressViolation(
            f"Message content at messages[{idx}] must be str, got {type(content).__name__}"
        )
    _validate_text_string(content, f"messages[{idx}].content")
    return {"role": role, "content": content}


def build_request(
    messages: Sequence[BrainMessage | Mapping[str, Any]],
    *,
    model: str,
    max_tokens: int | None = None,
    temperature: float | None = None,
    stream: bool = True,
    response_format: Mapping[str, Any] | None = None,
    extra: Mapping[str, Any] | None = None,
) -> BuiltRequest:
    """THE single place outbound brain request bodies are constructed and validated."""
    if not messages:
        raise EgressViolation("messages must not be empty")
    if not isinstance(model, str) or not model.strip():
        raise EgressViolation("model must be a non-empty string")

    normalized_messages = [_normalize_message(m, i) for i, m in enumerate(messages)]
    payload: dict[str, Any] = {
        "model": model,
        "messages": normalized_messages,
        "stream": stream,
    }
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    if temperature is not None:
        payload["temperature"] = temperature
    if response_format is not None:
        _validate_no_binary_or_vectors(response_format, "response_format")
        payload["response_format"] = dict(response_format)
    if extra is not None:
        _validate_no_binary_or_vectors(extra, "extra")
        for k, v in extra.items():
            if k in {"model", "messages", "stream"}:
                continue
            payload[k] = v

    body_bytes = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    body_sha256 = hashlib.sha256(body_bytes).hexdigest()
    return BuiltRequest(
        payload=payload,
        body_bytes=body_bytes,
        body_sha256=body_sha256,
        bytes_out=len(body_bytes),
    )


class EgressLog:
    """SQLite audit log for outbound brain requests (metadata + body SHA-256 only)."""

    def __init__(self, conn: aiosqlite.Connection) -> None:
        self._conn = conn
        self._initialized = False

    async def ensure_table(self) -> None:
        if self._initialized:
            return
        await self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS egress_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                turn_id TEXT NOT NULL,
                purpose TEXT NOT NULL,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                bytes_out INTEGER NOT NULL,
                tokens_in INTEGER NOT NULL,
                tokens_out INTEGER NOT NULL,
                cost_estimate REAL NOT NULL,
                body_sha256 TEXT NOT NULL
            )
            """
        )
        await self._conn.commit()
        self._initialized = True

    async def record(
        self,
        *,
        turn_id: str,
        purpose: str,
        provider: str,
        model: str,
        bytes_out: int,
        tokens_in: int = 0,
        tokens_out: int = 0,
        cost_estimate: float = 0.0,
        body_sha256: str,
        ts: str | None = None,
    ) -> None:
        await self.ensure_table()
        timestamp = ts or datetime.now(timezone.utc).isoformat()
        await self._conn.execute(
            """
            INSERT INTO egress_log (
                ts, turn_id, purpose, provider, model,
                bytes_out, tokens_in, tokens_out, cost_estimate, body_sha256
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                timestamp,
                turn_id,
                purpose,
                provider,
                model,
                bytes_out,
                tokens_in,
                tokens_out,
                cost_estimate,
                body_sha256,
            ),
        )
        await self._conn.commit()

    async def daily_spend(self, *, day_prefix: str | None = None) -> float:
        await self.ensure_table()
        prefix = day_prefix or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        async with self._conn.execute(
            "SELECT COALESCE(SUM(cost_estimate), 0.0) FROM egress_log WHERE ts LIKE ?",
            (f"{prefix}%",),
        ) as cursor:
            row = await cursor.fetchone()
            return float(row[0]) if row else 0.0

    async def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        await self.ensure_table()
        async with self._conn.execute(
            """
            SELECT ts, turn_id, purpose, provider, model,
                   bytes_out, tokens_in, tokens_out, cost_estimate, body_sha256
            FROM egress_log
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ) as cursor:
            rows = await cursor.fetchall()
            cols = [
                "ts",
                "turn_id",
                "purpose",
                "provider",
                "model",
                "bytes_out",
                "tokens_in",
                "tokens_out",
                "cost_estimate",
                "body_sha256",
            ]
            return [dict(zip(cols, r)) for r in rows]


class SpendTracker:
    """Tracks estimated USD spend against BRAIN_DAILY_USD_CAP."""

    def __init__(
        self,
        *,
        daily_cap_usd: float = 5.0,
        price_in_per_mtok: float = 0.15,
        price_out_per_mtok: float = 0.60,
        model_prices: Mapping[str, tuple[float, float]] | None = None,
        today_fn: Callable[[], str] | None = None,
    ) -> None:
        self.daily_cap_usd = daily_cap_usd
        self.price_in_per_mtok = price_in_per_mtok
        self.price_out_per_mtok = price_out_per_mtok
        self.model_prices = dict(model_prices) if model_prices else {}
        self._today_fn = today_fn or (lambda: datetime.now(timezone.utc).strftime("%Y-%m-%d"))
        self._in_memory_spend: dict[str, float] = {}

    @classmethod
    def from_settings(cls, settings: Any) -> SpendTracker:
        return cls(
            daily_cap_usd=float(getattr(settings, "BRAIN_DAILY_USD_CAP", 5.0)),
            price_in_per_mtok=float(getattr(settings, "BRAIN_PRICE_IN_PER_MTOK", 0.15)),
            price_out_per_mtok=float(getattr(settings, "BRAIN_PRICE_OUT_PER_MTOK", 0.60)),
        )

    def estimate_cost(self, tokens_in: int, tokens_out: int, model: str = "") -> float:
        p_in, p_out = self.model_prices.get(
            model, (self.price_in_per_mtok, self.price_out_per_mtok)
        )
        return (max(0, tokens_in) / 1_000_000.0) * p_in + (
            max(0, tokens_out) / 1_000_000.0
        ) * p_out

    def add_spend(self, cost_usd: float) -> None:
        day = self._today_fn()
        self._in_memory_spend[day] = self._in_memory_spend.get(day, 0.0) + max(0.0, cost_usd)

    async def current_spend(self, egress_log: EgressLog | None = None) -> float:
        day = self._today_fn()
        if egress_log is not None:
            return await egress_log.daily_spend(day_prefix=day)
        return self._in_memory_spend.get(day, 0.0)

    async def check_cap(self, egress_log: EgressLog | None = None) -> None:
        spent = await self.current_spend(egress_log)
        if self.daily_cap_usd <= 0 or spent >= self.daily_cap_usd:
            raise SpendCapReached(
                f"Daily brain spend cap reached (${spent:.4f} >= ${self.daily_cap_usd:.4f})"
            )


def check_enabled(settings: Any) -> None:
    """Enforce the BRAIN_ENABLED kill switch."""
    if not bool(getattr(settings, "BRAIN_ENABLED", True)):
        raise BrainDisabled("Brain is disabled (BRAIN_ENABLED=false)")


def get_api_key(settings: Any) -> str:
    """Read BRAIN_API_KEY from settings only (supports SecretStr or str)."""
    raw = getattr(settings, "BRAIN_API_KEY", "")
    if isinstance(raw, SecretStr):
        return raw.get_secret_value()
    return str(raw or "")


def redact_secret(text: str, secret: str) -> str:
    """Scrub a secret value from text before logging or raising."""
    if secret and secret in text:
        return text.replace(secret, "[REDACTED]")
    return text
