"""Tests for PerceptSettings defaults and env overrides."""

from __future__ import annotations

import pytest

from backend.config import PerceptSettings, percept_settings


def test_percept_settings_defaults() -> None:
    assert percept_settings.GLANCE_PROVIDER == "local_vlm"
    assert percept_settings.GLANCE_ALLOW_CLOUD_IMAGES is False
    assert percept_settings.GLANCE_MIN_INTERVAL_S == 2.0
    assert percept_settings.GLANCE_IDLE_INTERVAL_S == 120.0
    assert percept_settings.VLM_MODEL == "HuggingFaceTB/SmolVLM2-500M-Video-Instruct"
    assert percept_settings.VLM_DEVICE == "cuda"
    assert percept_settings.CAMERA_DEFAULT == "off"


def test_percept_settings_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GLANCE_PROVIDER", "off")
    monkeypatch.setenv("GLANCE_ALLOW_CLOUD_IMAGES", "true")
    monkeypatch.setenv("GLANCE_MIN_INTERVAL_S", "5")
    monkeypatch.setenv("GLANCE_IDLE_INTERVAL_S", "180")
    monkeypatch.setenv("VLM_MODEL", "HuggingFaceTB/SmolVLM2-256M-Video-Instruct")
    monkeypatch.setenv("VLM_DEVICE", "cpu")
    monkeypatch.setenv("CAMERA_DEFAULT", "on")

    cfg = PerceptSettings()
    assert cfg.GLANCE_PROVIDER == "off"
    assert cfg.GLANCE_ALLOW_CLOUD_IMAGES is True
    assert cfg.GLANCE_MIN_INTERVAL_S == 5.0
    assert cfg.GLANCE_IDLE_INTERVAL_S == 180.0
    assert cfg.VLM_MODEL == "HuggingFaceTB/SmolVLM2-256M-Video-Instruct"
    assert cfg.VLM_DEVICE == "cpu"
    assert cfg.CAMERA_DEFAULT == "on"
