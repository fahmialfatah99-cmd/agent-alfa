"""Tes konfigurasi Memory v2 (satu pembaca ALFA_MEMORY_V2)."""

from __future__ import annotations

import logging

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
