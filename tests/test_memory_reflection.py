"""Tes integrasi refleksi dengan Memory v2 dan redaksi rahasia (M3)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from alfa.memory import api, reflection

_FACTS = json.dumps(
    [
        {
            "key_topic": "Warna Favorit",
            "content": "Biru",
            "category": "preference",
        },
        {
            "key_topic": "kunci_api",
            "content": "api_key=sk-abcdefghijklmnopqrstuvwxyz123456",
            "category": "general",
        },
    ]
)


@pytest.fixture
def fake_brain(monkeypatch):
    monkeypatch.setattr(
        "alfa.core.brain.get_main_brain",
        lambda: {
            "api_key": "test-key",
            "provider": "gemini",
            "base_url": "",
            "model": "gemini-test",
        },
    )
    runner = AsyncMock(return_value=_FACTS)
    monkeypatch.setattr("alfa.core.brain.run_openai_agentic_turn", runner)
    return runner


@pytest.fixture
def legacy_saved(monkeypatch):
    calls: list[dict] = []

    async def _save(**kwargs):
        calls.append(kwargs)
        return "ok"

    monkeypatch.setattr("alfa.core.database.save_memory_fact", _save)
    return calls


@pytest.fixture
def v2_remembered(monkeypatch):
    calls: list[dict] = []

    def _remember(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(source_id=len(calls))

    monkeypatch.setattr(api, "remember", _remember)
    return calls


async def test_on_uses_memory_api_and_redacts_secrets(
    monkeypatch, fake_brain, v2_remembered, legacy_saved
):
    monkeypatch.setenv("ALFA_MEMORY_V2", "on")

    saved = await reflection.reflect_recent_conversation(
        1, [{"role": "user", "content": "warna saya biru"}]
    )

    assert saved == 2
    assert legacy_saved == []
    assert [call["source"] for call in v2_remembered] == ["reflection"] * 2
    assert v2_remembered[0]["sensitivity"] == "normal"
    assert v2_remembered[1]["sensitivity"] == "sensitive"
    assert "sk-" not in v2_remembered[1]["content"]
    assert "[REDACTED]" in v2_remembered[1]["content"]


async def test_off_keeps_legacy_save_and_still_redacts(
    monkeypatch, fake_brain, v2_remembered, legacy_saved
):
    monkeypatch.setenv("ALFA_MEMORY_V2", "off")

    saved = await reflection.reflect_recent_conversation(
        1, [{"role": "user", "content": "warna saya biru"}]
    )

    assert saved == 2
    assert v2_remembered == []
    assert len(legacy_saved) == 2
    assert "sk-" not in legacy_saved[1]["content"]
    assert "[REDACTED]" in legacy_saved[1]["content"]


async def test_fact_save_failure_is_skipped(
    monkeypatch, fake_brain, legacy_saved
):
    monkeypatch.setenv("ALFA_MEMORY_V2", "off")

    async def _boom(**_kwargs):
        raise RuntimeError

    monkeypatch.setattr("alfa.core.database.save_memory_fact", _boom)

    saved = await reflection.reflect_recent_conversation(
        1, [{"role": "user", "content": "warna saya biru"}]
    )

    assert saved == 0


async def test_v2_failure_is_skipped(monkeypatch, fake_brain, legacy_saved):
    monkeypatch.setenv("ALFA_MEMORY_V2", "on")

    def _boom(**_kwargs):
        raise RuntimeError

    monkeypatch.setattr(api, "remember", _boom)

    saved = await reflection.reflect_recent_conversation(
        1, [{"role": "user", "content": "warna saya biru"}]
    )

    assert saved == 0
    assert legacy_saved == []


async def test_empty_history_returns_zero(monkeypatch, fake_brain):
    monkeypatch.setenv("ALFA_MEMORY_V2", "on")

    assert await reflection.reflect_recent_conversation(1, []) == 0


async def test_invalid_json_returns_zero(monkeypatch, fake_brain, legacy_saved):
    monkeypatch.setenv("ALFA_MEMORY_V2", "off")
    fake_brain.return_value = "bukan json"

    assert await reflection.reflect_recent_conversation(
        1, [{"role": "user", "content": "halo"}]
    ) == 0
