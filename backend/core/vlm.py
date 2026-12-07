"""Local VLM engine, SmolVLM2 wrapper, JSON repair, and GLANCE_PROVIDER gating."""

from __future__ import annotations

import asyncio
import functools
import io
import json
import logging
import re
from collections.abc import Sequence
from concurrent.futures import Executor
from typing import Any, Literal, Protocol, runtime_checkable

from PIL import Image

from backend.core.glance import GlanceStage, SceneNote, validate_keyframe

logger = logging.getLogger(__name__)

GlanceProvider = Literal["local_vlm", "off", "brain"]
DEFAULT_VLM_MODEL = "HuggingFaceTB/SmolVLM2-500M-Video-Instruct"

_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)
_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")


class GlanceConfigError(ValueError):
    """Raised when GLANCE_PROVIDER configuration violates privacy/policy rules."""


class VlmJsonError(ValueError):
    """Raised when VLM output cannot be parsed into SceneNote after one repair retry."""


@runtime_checkable
class LocalVlm(Protocol):
    """Synchronous local vision-language model interface (run in an executor)."""

    def generate(
        self, jpeg_bytes: bytes, prompt: str, *, max_tokens: int = 220
    ) -> str: ...


class SmolVlmEngine:
    """Lazy-loading HuggingFaceTB/SmolVLM2-500M-Video-Instruct engine.

    Imports `torch` and `transformers` lazily on first load so unit tests and
    CPU-only environments never pay import or GPU cost.
    """

    def __init__(
        self,
        model_id: str = DEFAULT_VLM_MODEL,
        *,
        device: str = "cuda",
    ) -> None:
        self.model_id = model_id
        self.device = device
        self._processor: Any = None
        self._model: Any = None
        self._torch: Any = None

    def _ensure_loaded(self) -> None:
        if self._model is not None:
            return
        import torch
        from transformers import AutoModelForImageTextToText, AutoProcessor

        dtype = torch.bfloat16 if self.device.startswith("cuda") else torch.float32
        logger.info("Loading local VLM %s on %s", self.model_id, self.device)
        self._processor = AutoProcessor.from_pretrained(self.model_id)
        self._model = AutoModelForImageTextToText.from_pretrained(
            self.model_id, torch_dtype=dtype
        ).to(self.device)
        self._model.eval()
        self._torch = torch

    def generate(
        self, jpeg_bytes: bytes, prompt: str, *, max_tokens: int = 220
    ) -> str:
        self._ensure_loaded()
        with Image.open(io.BytesIO(jpeg_bytes)) as img:
            rgb = img.convert("RGB")

        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "image"},
                    {"type": "text", "text": prompt},
                ],
            }
        ]
        text_prompt = self._processor.apply_chat_template(
            messages, add_generation_prompt=True
        )
        inputs = self._processor(
            text=text_prompt, images=[rgb], return_tensors="pt"
        ).to(self.device)

        with self._torch.no_grad():
            output_ids = self._model.generate(
                **inputs, max_new_tokens=max_tokens, do_sample=False
            )

        prompt_len = inputs["input_ids"].shape[-1]
        generated_ids = output_ids[:, prompt_len:]
        return self._processor.batch_decode(
            generated_ids, skip_special_tokens=True
        )[0].strip()


class FakeVlm:
    """Deterministic in-memory VLM for tests."""

    def __init__(self, responses: Sequence[str] | None = None) -> None:
        self._responses = list(responses or [])
        self.prompts: list[str] = []
        self.calls: int = 0

    def generate(
        self, jpeg_bytes: bytes, prompt: str, *, max_tokens: int = 220
    ) -> str:
        self.calls += 1
        self.prompts.append(prompt)
        if self._responses:
            return self._responses.pop(0)
        return json.dumps(
            {
                "scene": "desk with laptop",
                "activity": "working",
                "objects": ["laptop"],
                "person_present": True,
                "expressions": {
                    "face": "neutral",
                    "gaze": "screen",
                    "posture": "upright",
                },
                "changes": "none",
            }
        )


def build_glance_prompt(previous: SceneNote | None = None) -> str:
    """Build the JSON-constrained SceneNote prompt per plan §7.5."""
    prev_block = (
        f"Previous SceneNote: {previous.model_dump_json()}\n"
        if previous is not None
        else "Previous SceneNote: null\n"
    )
    return (
        "Describe this webcam frame as a single JSON object matching this exact schema:\n"
        '{"scene": str, "activity": str, "objects": [str], "person_present": bool, '
        '"expressions": {"face": str, "gaze": str, "posture": str}, "changes": str}\n'
        "Rules:\n"
        "- Describe the person first.\n"
        '- If a face is small or obscured, set expressions.face to "unclear".\n'
        "- Never infer feelings beyond the visible expression.\n"
        "- Set changes relative to the previous SceneNote (or 'initial' if null).\n"
        f"{prev_block}"
        "Output ONLY valid JSON, with no markdown fences or extra commentary."
    )


def build_ask_prompt(question: str) -> str:
    """Build a concise visual-question prompt for the `[look]` route."""
    return (
        "Answer the question about this webcam frame in 1-2 short, factual sentences. "
        "Describe only what is directly visible; if a face is small or obscured, say it is unclear; "
        "never infer feelings beyond the visible expression.\n"
        f"Question: {question.strip()}"
    )


def _extract_json_candidate(raw: str) -> str:
    text = raw.strip()
    fence_match = _CODE_FENCE_RE.search(text)
    if fence_match:
        text = fence_match.group(1).strip()

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end >= start:
        text = text[start : end + 1]

    # Normalize smart quotes and trailing commas
    text = text.replace("\u201c", '"').replace("\u201d", '"')
    text = _TRAILING_COMMA_RE.sub(r"\1", text)
    return text


def parse_scene_note(raw: str) -> SceneNote:
    """Extract, lightly repair, and validate a SceneNote from raw VLM text."""
    candidate = _extract_json_candidate(raw)
    try:
        data = json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise VlmJsonError(f"Invalid JSON from VLM: {exc}") from exc

    if not isinstance(data, dict):
        raise VlmJsonError("VLM output JSON must be an object")

    try:
        return SceneNote.model_validate(data)
    except Exception as exc:
        raise VlmJsonError(f"SceneNote schema validation failed: {exc}") from exc


class LocalVlmGlance:
    """GlanceStage backed by a LocalVlm running in an executor."""

    def __init__(
        self,
        vlm: LocalVlm,
        *,
        executor: Executor | None = None,
        max_tokens: int = 220,
    ) -> None:
        self._vlm = vlm
        self._executor = executor
        self._max_tokens = max_tokens

    async def _run_vlm(self, jpeg_bytes: bytes, prompt: str, max_tokens: int) -> str:
        loop = asyncio.get_running_loop()
        fn = functools.partial(
            self._vlm.generate, jpeg_bytes, prompt, max_tokens=max_tokens
        )
        return await loop.run_in_executor(self._executor, fn)

    async def glance(
        self, jpeg_bytes: bytes, previous: SceneNote | None = None
    ) -> SceneNote:
        validate_keyframe(jpeg_bytes)
        prompt = build_glance_prompt(previous)
        raw = await self._run_vlm(jpeg_bytes, prompt, self._max_tokens)
        try:
            return parse_scene_note(raw)
        except VlmJsonError as first_err:
            # One repair retry
            repair_prompt = (
                f"{prompt}\n\n"
                f"Your previous output was invalid ({first_err}). "
                "Fix the formatting and output ONLY valid JSON matching the schema."
            )
            repaired_raw = await self._run_vlm(
                jpeg_bytes, repair_prompt, self._max_tokens
            )
            return parse_scene_note(repaired_raw)

    async def ask(self, jpeg_bytes: bytes, question: str) -> str:
        validate_keyframe(jpeg_bytes)
        prompt = build_ask_prompt(question)
        answer = await self._run_vlm(jpeg_bytes, prompt, 160)
        return answer.strip()


def create_glance_stage(
    *,
    provider: str = "local_vlm",
    allow_cloud_images: bool = False,
    vlm_model: str = DEFAULT_VLM_MODEL,
    vlm_device: str = "cuda",
    vlm: LocalVlm | None = None,
    brain_stage: GlanceStage | None = None,
    executor: Executor | None = None,
) -> GlanceStage | None:
    """Construct the configured GlanceStage, enforcing hybrid-poc.md §8 privacy rules."""
    norm = provider.strip().lower()
    if norm == "off":
        return None
    if norm == "local_vlm":
        engine = vlm if vlm is not None else SmolVlmEngine(vlm_model, device=vlm_device)
        return LocalVlmGlance(engine, executor=executor)
    if norm == "brain":
        if not allow_cloud_images:
            raise GlanceConfigError(
                "GLANCE_PROVIDER=brain is refused unless GLANCE_ALLOW_CLOUD_IMAGES=true "
                "(hybrid-poc.md §8)"
            )
        if brain_stage is None:
            raise GlanceConfigError(
                "GLANCE_PROVIDER=brain requires a multimodal brain_stage"
            )
        return brain_stage
    raise GlanceConfigError(f"Unknown GLANCE_PROVIDER: {provider!r}")
