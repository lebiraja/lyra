"""Tests for brain settings in backend/config.py."""

from pydantic import SecretStr

from backend.config import BrainSettings, Settings, settings
from backend.core.brain import OpenAICompatBrain, make_brain


def test_brain_settings_defaults_and_secret_str() -> None:
    assert isinstance(settings, Settings)
    assert isinstance(settings, BrainSettings)
    assert settings.BRAIN_PROVIDER == "openai_compat"
    assert isinstance(settings.BRAIN_API_KEY, SecretStr)
    assert settings.BRAIN_API_KEY.get_secret_value() == ""
    assert settings.BRAIN_MODEL_REPLY == ""
    assert settings.BRAIN_MODEL_THINK == ""
    assert settings.BRAIN_MODEL_UTIL == ""
    assert settings.BRAIN_ENABLED is True
    assert settings.BRAIN_FALLBACK == "none"
    assert settings.BRAIN_DAILY_USD_CAP == 5.0
    assert settings.BRAIN_TTFT_TIMEOUT_S == 3.0
    assert settings.BRAIN_STALL_TIMEOUT_S == 4.0
    assert settings.BRAIN_PRICE_IN_PER_MTOK > 0
    assert settings.BRAIN_PRICE_OUT_PER_MTOK > 0
    assert settings.MEMORY_JOBS_BRAIN == "api"

    brain = make_brain(settings)
    assert isinstance(brain, OpenAICompatBrain)
