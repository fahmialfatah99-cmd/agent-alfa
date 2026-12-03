"""Tes policy local-first (M0: policy + diagnostik, tanpa enforcement runtime)."""

from __future__ import annotations

import logging

import pytest

from alfa.core import local_first


def test_default_mode_is_off_and_allows_cloud():
    assert local_first.mode({}) == "off"
    for kind in ("brain", "embedding", "reflection", "graph"):
        assert local_first.allows_cloud(kind, {}) is True


def test_mode_is_case_insensitive_and_trimmed():
    assert local_first.mode({"ALFA_LOCAL_FIRST": " Prefer "}) == "prefer"
    assert local_first.mode({"ALFA_LOCAL_FIRST": "STRICT"}) == "strict"


def test_invalid_mode_falls_back_to_off_and_warns(caplog):
    raw = "strict-ish-tidak-valid"
    with caplog.at_level(logging.WARNING, logger="Core.LocalFirst"):
        assert local_first.mode({"ALFA_LOCAL_FIRST": raw}) == "off"

    assert "tidak valid" in caplog.text
    assert raw in caplog.text


def test_strict_denies_cloud_for_every_covered_kind():
    env = {"ALFA_LOCAL_FIRST": "strict"}
    for kind in ("brain", "embedding", "reflection", "graph"):
        assert local_first.allows_cloud(kind, env) is False


def test_prefer_still_allows_cloud():
    env = {"ALFA_LOCAL_FIRST": "prefer"}
    for kind in ("brain", "embedding", "reflection", "graph"):
        assert local_first.allows_cloud(kind, env) is True


def test_unknown_kind_raises():
    with pytest.raises(ValueError, match="tidak dikenal"):
        local_first.allows_cloud("tool", {})  # type: ignore[arg-type]


def test_local_brain_config_defaults():
    config = local_first.local_brain_config(env={})

    assert config["provider"] == "ollama"
    assert config["model"] == "hermes3:latest"
    assert config["base_url"] == "http://localhost:11434/v1"
    assert config["api_key"] == "ollama"
    assert config["key_id"] is None


def test_local_brain_config_reads_env_and_override():
    env = {
        "ALFA_LOCAL_BRAIN_MODEL": "env-model",
        "ALFA_LOCAL_BRAIN_URL": "http://127.0.0.1:9999/v1",
        "OLLAMA_MODEL": "fallback-model",
    }

    config = local_first.local_brain_config(env=env)
    assert config["model"] == "env-model"
    assert config["base_url"] == "http://127.0.0.1:9999/v1"

    override = local_first.local_brain_config(override_model="override-model", env=env)
    assert override["model"] == "override-model"


def test_local_brain_config_falls_back_to_ollama_env():
    env = {
        "OLLAMA_MODEL": "ollama-model",
        "OLLAMA_BASE_URL": "http://localhost:11434/v1",
    }
    config = local_first.local_brain_config(env=env)
    assert config["model"] == "ollama-model"
    assert config["base_url"] == "http://localhost:11434/v1"


def test_describe_reports_cloud_matrix_and_no_secret():
    env = {
        "ALFA_LOCAL_FIRST": "strict",
        "ALFA_LOCAL_BRAIN_MODEL": "model-lokal",
        "GEMINI_API_KEY": "rahasia-jangan-cetak",
    }
    info = local_first.describe(env)

    assert info["mode"] == "strict"
    assert info["local_brain"]["model"] == "model-lokal"
    assert info["local_brain"]["model_explicit"] is True
    assert all(value is False for value in info["cloud_allowed"].values())
    assert "rahasia-jangan-cetak" not in repr(info)


def test_describe_warns_when_offline_mode_is_off_policy():
    info = local_first.describe({"ALFA_OFFLINE_MODE": "true"})

    assert info["mode"] == "off"
    assert info["offline_mode"] is True
    assert "embedding/graf" in info["warning"]


def test_describe_marks_invalid_mode():
    info = local_first.describe({"ALFA_LOCAL_FIRST": "kadang-kadang"})

    assert info["mode"] == "off"
    assert "tidak valid" in info["warning"]
