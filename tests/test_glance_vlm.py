"""Tests for backend.core.vlm (LocalVlm, JSON repair, GLANCE_PROVIDER gating)."""

from __future__ import annotations

import io
import json
import sys

import pytest
from PIL import Image

from backend.core.glance import SceneExpressions, SceneNote
from backend.core.vlm import (
    FakeVlm,
    GlanceConfigError,
    LocalVlmGlance,
    SmolVlmEngine,
    VlmJsonError,
    build_glance_prompt,
    create_glance_stage,
    parse_scene_note,
)


def _make_jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (160, 120), color=(10, 20, 30)).save(buf, format="JPEG")
    return buf.getvalue()


def test_build_glance_prompt_includes_rules_and_previous() -> None:
    prev = SceneNote(
        scene="desk",
        activity="reading",
        objects=["book"],
        person_present=True,
        expressions=SceneExpressions(face="neutral", gaze="down", posture="upright"),
        changes="initial",
    )
    prompt = build_glance_prompt(prev)
    assert "Describe the person first" in prompt
    assert '"unclear"' in prompt
    assert "Never infer feelings beyond the visible expression" in prompt
    assert '"reading"' in prompt


def test_parse_scene_note_repairs_fences_and_trailing_commas() -> None:
    raw = """Here is the observation:
```json
{
  "scene": "dim room",
  "activity": "typing",
  "objects": ["laptop", "mug",],
  "person_present": true,
  "expressions": {"face": "unclear", "gaze": "screen", "posture": "slouched",},
  "changes": "none",
}
```"""
    note = parse_scene_note(raw)
    assert note.scene == "dim room"
    assert note.objects == ["laptop", "mug"]
    assert note.expressions.face == "unclear"


@pytest.mark.asyncio
async def test_local_vlm_glance_retries_once_on_invalid_json() -> None:
    valid_json = json.dumps(
        {
            "scene": "desk",
            "activity": "coding",
            "objects": ["laptop"],
            "person_present": True,
            "expressions": {"face": "neutral", "gaze": "screen", "posture": "upright"},
            "changes": "none",
        }
    )
    vlm = FakeVlm(responses=["not valid json at all", valid_json])
    stage = LocalVlmGlance(vlm)

    note = await stage.glance(_make_jpeg())
    assert note.activity == "coding"
    assert vlm.calls == 2
    assert "previous output was invalid" in vlm.prompts[1]


@pytest.mark.asyncio
async def test_local_vlm_glance_fails_after_one_retry() -> None:
    vlm = FakeVlm(responses=["{bad", "{still bad"])
    stage = LocalVlmGlance(vlm)

    with pytest.raises(VlmJsonError):
        await stage.glance(_make_jpeg())
    assert vlm.calls == 2


@pytest.mark.asyncio
async def test_local_vlm_ask() -> None:
    vlm = FakeVlm(responses=["  There is a ceramic mug next to the laptop.  "])
    stage = LocalVlmGlance(vlm)
    answer = await stage.ask(_make_jpeg(), "What is on the desk?")
    assert answer == "There is a ceramic mug next to the laptop."


def test_glance_provider_gating() -> None:
    assert create_glance_stage(provider="off") is None

    stage = create_glance_stage(provider="local_vlm", vlm=FakeVlm())
    assert isinstance(stage, LocalVlmGlance)

    # brain MUST be refused unless GLANCE_ALLOW_CLOUD_IMAGES=true
    with pytest.raises(GlanceConfigError, match="GLANCE_ALLOW_CLOUD_IMAGES=true"):
        create_glance_stage(provider="brain", allow_cloud_images=False)

    fake_brain = LocalVlmGlance(FakeVlm())
    allowed = create_glance_stage(
        provider="brain", allow_cloud_images=True, brain_stage=fake_brain
    )
    assert allowed is fake_brain

    with pytest.raises(GlanceConfigError, match="Unknown GLANCE_PROVIDER"):
        create_glance_stage(provider="invalid")


def test_smolvlm_engine_does_not_import_torch_on_init() -> None:
    engine = SmolVlmEngine()
    assert engine.model_id == "HuggingFaceTB/SmolVLM2-500M-Video-Instruct"
    assert engine._model is None
    # Verify torch/transformers were not imported just by instantiating SmolVlmEngine
    assert "transformers" not in sys.modules
