"""Tes guard local-first M4: otak, fallback provider, dan graf."""

from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest

from alfa.bot.pipeline import provider_adapter
from alfa.core.brain import client
from alfa.memory.graph_rag import _llm


def _clear_brain_env(monkeypatch):
    for key in (
        "ALFA_LOCAL_FIRST",
        "ALFA_LOCAL_BRAIN_MODEL",
        "ALFA_LOCAL_BRAIN_URL",
        "ALFA_OFFLINE_MODE",
        "OLLAMA_MODEL",
        "OLLAMA_BASE_URL",
        "GEMINI_API_KEY",
        "GEMINI_MODEL",
    ):
        monkeypatch.delenv(key, raising=False)


def test_brain_strict_uses_local_config(monkeypatch):
    _clear_brain_env(monkeypatch)
    monkeypatch.setenv("ALFA_LOCAL_FIRST", "strict")
    monkeypatch.setenv("ALFA_LOCAL_BRAIN_MODEL", "hermes3:test")

    brain = client.get_main_brain()

    assert brain["provider"] == "ollama"
    assert brain["model"] == "hermes3:test"
    assert brain["base_url"].startswith("http://")
    assert brain["api_key"] == "ollama"


def test_brain_prefer_uses_local_only_when_model_explicit(monkeypatch):
    _clear_brain_env(monkeypatch)
    monkeypatch.setenv("ALFA_LOCAL_FIRST", "prefer")
    monkeypatch.setenv("OLLAMA_MODEL", "hermes3:env")
    monkeypatch.setattr(
        "alfa.core.database.get_main_brain_key_id", lambda: None
    )
    monkeypatch.setattr(
        "alfa.core.database.get_active_api_key_sync", lambda _provider: None
    )
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-test")

    without_explicit = client.get_main_brain()
    assert without_explicit["provider"] == "gemini"

    monkeypatch.setenv("ALFA_LOCAL_BRAIN_MODEL", "hermes3:local")
    with_explicit = client.get_main_brain()
    assert with_explicit["provider"] == "ollama"
    assert with_explicit["model"] == "hermes3:local"


def test_brain_prefer_offline_mode_still_wins_without_local_model(monkeypatch):
    _clear_brain_env(monkeypatch)
    monkeypatch.setenv("ALFA_LOCAL_FIRST", "prefer")
    monkeypatch.setenv("ALFA_OFFLINE_MODE", "true")
    monkeypatch.setenv("OLLAMA_MODEL", "hermes3:offline")

    brain = client.get_main_brain()

    assert brain["provider"] == "ollama"
    assert brain["model"] == "hermes3:offline"


def test_brain_off_ignores_local_first_model(monkeypatch):
    _clear_brain_env(monkeypatch)
    monkeypatch.setenv("ALFA_LOCAL_FIRST", "off")
    monkeypatch.setenv("ALFA_LOCAL_BRAIN_MODEL", "hermes3:local")
    monkeypatch.setattr(
        "alfa.core.database.get_main_brain_key_id", lambda: None
    )
    monkeypatch.setattr(
        "alfa.core.database.get_active_api_key_sync", lambda _provider: None
    )
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-test")

    brain = client.get_main_brain()

    assert brain["provider"] == "gemini"
    assert brain["model"] == "gemini-test"


async def test_alt_provider_keys_skipped_in_strict(monkeypatch):
    monkeypatch.setenv("ALFA_LOCAL_FIRST", "strict")

    def _boom(**_kwargs):
        raise AssertionError

    db = SimpleNamespace(list_active_keys_sync=_boom)
    reply = await provider_adapter.try_alt_provider_keys(
        db=db,
        mb=None,
        system_instruction="",
        user_prompt="halo",
        history_msgs=[],
        user_id=1,
        approval_gate=object(),
    )

    assert reply == ""


def test_graph_strict_returns_empty_without_client(monkeypatch):
    monkeypatch.setenv("ALFA_LOCAL_FIRST", "strict")
    monkeypatch.setattr(
        _llm,
        "_get_gemini_client",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError),
    )

    assert _llm.extract_triples_with_llm("teks", "dokumen") == []


def test_graph_prefer_logs_cloud_fallback(monkeypatch, caplog):
    monkeypatch.setenv("ALFA_LOCAL_FIRST", "prefer")
    fake_client = SimpleNamespace(
        models=SimpleNamespace(
            generate_content=lambda **_kwargs: SimpleNamespace(text="[]")
        )
    )

    with caplog.at_level(logging.INFO, logger="alfa.memory.graph_rag._llm"):
        result = _llm.extract_triples_with_llm(
            "teks", "dokumen", client=fake_client
        )

    assert result == []
    assert "local_first_cloud_fallback kind=graph" in caplog.text


def test_graph_off_does_not_log_cloud_fallback(monkeypatch, caplog):
    monkeypatch.setenv("ALFA_LOCAL_FIRST", "off")
    fake_client = SimpleNamespace(
        models=SimpleNamespace(
            generate_content=lambda **_kwargs: SimpleNamespace(text="[]")
        )
    )

    with caplog.at_level(logging.INFO, logger="alfa.memory.graph_rag._llm"):
        _llm.extract_triples_with_llm("teks", "dokumen", client=fake_client)

    assert "local_first_cloud_fallback" not in caplog.text


@pytest.mark.parametrize("mode", ["off", "prefer", "strict"])
def test_use_local_brain_contract(mode, monkeypatch):
    _clear_brain_env(monkeypatch)
    monkeypatch.setenv("ALFA_LOCAL_FIRST", mode)

    assert client.local_first.use_local_brain() is (mode == "strict")

    monkeypatch.setenv("ALFA_LOCAL_BRAIN_MODEL", "hermes3:test")
    assert client.local_first.use_local_brain() is (mode != "off")
