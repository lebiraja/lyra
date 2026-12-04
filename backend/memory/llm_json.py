"""Schema-validated calls to the UtilityLLM with one repair retry (E19, E30)."""

from __future__ import annotations

import json
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from backend.memory.interfaces import UtilityLLM

ModelT = TypeVar("ModelT", bound=BaseModel)


async def call_validated(
    llm: UtilityLLM, messages: list[dict[str, str]], model: type[ModelT], *, purpose: str
) -> ModelT:
    """Ask for JSON matching `model`; on a malformed answer ask once more with the error, then raise."""
    schema = model.model_json_schema(by_alias=True)
    try:
        raw = await llm.utility_json(messages, schema, purpose=purpose)
        return model.model_validate(raw)
    except (ValidationError, ValueError) as first:
        repair = [
            *messages,
            {
                "role": "user",
                "content": f"Your last answer was not valid ({str(first)[:300]}). "
                f"Reply again with only JSON matching the schema.",
            },
        ]
        raw = await llm.utility_json(repair, schema, purpose=f"{purpose}_repair")
        return model.model_validate(raw)


def window_json(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False)
