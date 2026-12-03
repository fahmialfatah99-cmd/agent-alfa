"""Tes konfigurasi Memory v2 (satu pembaca ALFA_MEMORY_V2)."""

from __future__ import annotations

import logging

import pytest

from alfa.memory import config


def test_memory_mode_default_off():
    assert config.memory_mode({}) == "off"


def test_memory_mode_reads_shadow_and_on():
    assert config.memory_mode({"ALFA_MEMORY_V2": "shadow"}) == "shadow"
    assert config.memory_mode({"ALFA_MEMORY_V2": " ON "}) == "on"


def test_memory_mode_invalid_falls_back_to_off(caplog):
    raw = "aktif-terus"
    with caplog.at_level(logging.WARNING, logger="Memory.Config"):
        assert config.memory_mode({"ALFA_MEMORY_V2": raw}) == "off"

    assert "tidak valid" in caplog.text
    assert raw in caplog.text


def test_backfill_batch_default_is_200():
    assert config.backfill_batch({}) == 200


def test_backfill_batch_is_clamped():
    assert config.backfill_batch({"ALFA_MEMORY_BACKFILL_BATCH": "0"}) == 1
    assert config.backfill_batch({"ALFA_MEMORY_BACKFILL_BATCH": "999999"}) == 5000


def test_backfill_batch_invalid_uses_default():
    assert config.backfill_batch({"ALFA_MEMORY_BACKFILL_BATCH": "banyak"}) == 200


def test_recall_settings_defaults():
    assert config.recall_items({}) == 8
    assert config.recall_tokens({}) == 1200
    assert config.recall_halflife_days({}) == 30


def test_recall_settings_are_clamped():
    assert config.recall_items({"ALFA_MEMORY_RECALL_ITEMS": "0"}) == 1
    assert config.recall_items({"ALFA_MEMORY_RECALL_ITEMS": "999"}) == 50
    assert config.recall_tokens({"ALFA_MEMORY_RECALL_TOKENS": "1"}) == 128
    assert config.recall_tokens({"ALFA_MEMORY_RECALL_TOKENS": "99999"}) == 8000
    assert (
        config.recall_halflife_days({"ALFA_MEMORY_RECALL_HALFLIFE_DAYS": "99999"})
        == 3650
    )


def test_shadow_sample_default_and_clamped():
    assert config.shadow_sample({}) == pytest.approx(0.1)
    assert config.shadow_sample({"ALFA_MEMORY_SHADOW_SAMPLE": "-2"}) == 0.0
    assert config.shadow_sample({"ALFA_MEMORY_SHADOW_SAMPLE": "3"}) == 1.0


def test_shadow_sample_invalid_uses_default(caplog):
    with caplog.at_level(logging.WARNING, logger="Memory.Config"):
        value = config.shadow_sample({"ALFA_MEMORY_SHADOW_SAMPLE": "sering"})

    assert value == pytest.approx(0.1)
    assert "bukan angka" in caplog.text


def test_revision_retention_defaults_and_bounds():
    assert config.revisions_keep({}) == 20
    assert config.revisions_days({}) == 365
    assert config.revisions_keep({"ALFA_MEMORY_REVISIONS_KEEP": "0"}) == 1
    assert config.revisions_days({"ALFA_MEMORY_REVISIONS_DAYS": "99999"}) == 3650
