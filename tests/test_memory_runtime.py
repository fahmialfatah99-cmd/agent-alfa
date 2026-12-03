"""Tes integrasi runtime Memory v2 (M3) tanpa DB/jaringan."""

from __future__ import annotations

import logging
import time

import pytest

from alfa.memory import api, runtime


def _fail(*_args, **_kwargs):
    raise AssertionError


async def test_recall_off_never_touches_api(monkeypatch):
    monkeypatch.setattr(api, "recall", _fail)

    assert await runtime.recall_for_turn(1, "halo", env={"ALFA_MEMORY_V2": "off"}) is None


async def test_recall_shadow_never_touches_api(monkeypatch):
    monkeypatch.setattr(api, "recall", _fail)

    assert (
        await runtime.recall_for_turn(1, "halo", env={"ALFA_MEMORY_V2": "shadow"})
        is None
    )


async def test_recall_blank_query_is_skipped(monkeypatch):
    monkeypatch.setattr(api, "recall", _fail)

    assert await runtime.recall_for_turn(1, "   ", env={"ALFA_MEMORY_V2": "on"}) is None


async def test_recall_on_returns_result(monkeypatch):
    sentinel = object()
    calls: list[tuple[int, str]] = []

    def _recall(user_id, query):
        calls.append((user_id, query))
        return sentinel

    monkeypatch.setattr(api, "recall", _recall)

    result = await runtime.recall_for_turn(
        7, "warna favorit", env={"ALFA_MEMORY_V2": "on"}
    )

    assert result is sentinel
    assert calls == [(7, "warna favorit")]


async def test_recall_failure_falls_back_to_legacy(monkeypatch, caplog):
    def _boom(*_args, **_kwargs):
        raise RuntimeError

    monkeypatch.setattr(api, "recall", _boom)

    with caplog.at_level(logging.WARNING, logger="Memory.Runtime"):
        result = await runtime.recall_for_turn(
            1, "rahasia query", env={"ALFA_MEMORY_V2": "on"}
        )

    assert result is None
    assert "memakai legacy" in caplog.text
    assert "rahasia query" not in caplog.text


async def test_recall_timeout_falls_back_to_legacy(monkeypatch):
    def _slow(*_args, **_kwargs):
        time.sleep(0.25)
        return object()

    monkeypatch.setattr(api, "recall", _slow)

    result = await runtime.recall_for_turn(
        1, "lambat", env={"ALFA_MEMORY_V2": "on"}, timeout=0.1
    )

    assert result is None


async def test_shadow_skipped_when_off_or_on():
    assert (
        runtime.schedule_shadow_compare(1, "halo", [], env={"ALFA_MEMORY_V2": "off"})
        is None
    )
    assert (
        runtime.schedule_shadow_compare(1, "halo", [], env={"ALFA_MEMORY_V2": "on"})
        is None
    )


async def test_shadow_skipped_when_not_sampled():
    env = {"ALFA_MEMORY_V2": "shadow", "ALFA_MEMORY_SHADOW_SAMPLE": "0"}

    assert runtime.schedule_shadow_compare(1, "halo", [], env=env) is None


async def test_shadow_runs_in_background_and_never_raises(monkeypatch, caplog):
    def _boom(*_args, **_kwargs):
        raise RuntimeError

    monkeypatch.setattr(api, "shadow_compare", _boom)
    env = {"ALFA_MEMORY_V2": "shadow", "ALFA_MEMORY_SHADOW_SAMPLE": "1"}

    with caplog.at_level(logging.WARNING, logger="Memory.Runtime"):
        task = runtime.schedule_shadow_compare(
            1, "halo", [{"key_topic": "a"}], env=env
        )
        assert task is not None
        await runtime.wait_shadow_tasks()

    assert "memory_v2_shadow gagal" in caplog.text
    assert task.done()


async def test_shadow_passes_snapshot_to_api(monkeypatch):
    seen: list[tuple] = []

    def _compare(user_id, query, legacy_items, *, env=None):
        seen.append((user_id, query, list(legacy_items), dict(env or {})))
        return {"skipped": False}

    monkeypatch.setattr(api, "shadow_compare", _compare)
    env = {"ALFA_MEMORY_V2": "shadow", "ALFA_MEMORY_SHADOW_SAMPLE": "1"}

    runtime.schedule_shadow_compare(
        3, "warna", [{"key_topic": "warna", "content": "biru"}], env=env
    )
    await runtime.wait_shadow_tasks()

    assert seen
    assert seen[0][:3] == (
        3,
        "warna",
        [{"key_topic": "warna", "content": "biru"}],
    )


def test_mode_reads_environment():
    assert runtime.mode({}) == "off"
    assert runtime.mode({"ALFA_MEMORY_V2": "shadow"}) == "shadow"
    assert runtime.mode({"ALFA_MEMORY_V2": "on"}) == "on"
    assert runtime.mode({"ALFA_MEMORY_V2": "aneh"}) == "off"


@pytest.mark.parametrize("query", ["", "   ", None])
async def test_recall_empty_query_variants(monkeypatch, query):
    monkeypatch.setattr(api, "recall", _fail)

    assert (
        await runtime.recall_for_turn(1, query, env={"ALFA_MEMORY_V2": "on"})
        is None
    )
