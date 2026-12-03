"""Konfigurasi Memory v2 (satu-satunya pembaca ``ALFA_MEMORY_V2``).

Nilai env dibaca saat dipanggil, bukan saat import, supaya tes dan operator
bisa mengubahnya tanpa restart proses. Modul ini hanya memakai stdlib.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from typing import Literal

logger = logging.getLogger("Memory.Config")

Mode = Literal["off", "shadow", "on"]

_MODES: frozenset[str] = frozenset({"off", "shadow", "on"})
_warned_invalid: set[str] = set()


def _source(env: Mapping[str, str] | None) -> Mapping[str, str]:
    return env if env is not None else os.environ


def _text(env: Mapping[str, str] | None, key: str, default: str = "") -> str:
    raw = _source(env).get(key)
    if not isinstance(raw, str):
        return default
    value = raw.strip()
    return value or default


def memory_mode(env: Mapping[str, str] | None = None) -> Mode:
    """Mode Memory v2 aktif: ``off`` (default), ``shadow``, atau ``on``."""
    raw = _text(env, "ALFA_MEMORY_V2", "off").lower()
    if raw in _MODES:
        return raw  # type: ignore[return-value]
    if raw not in _warned_invalid:
        _warned_invalid.add(raw)
        logger.warning("ALFA_MEMORY_V2=%r tidak valid; memakai 'off'", raw)
    return "off"


def _int_env(
    env: Mapping[str, str] | None,
    key: str,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    raw = _text(env, key)
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        logger.warning("%s=%r bukan angka; memakai %d", key, raw, default)
        return default
    return max(minimum, min(maximum, value))


def backfill_batch(env: Mapping[str, str] | None = None) -> int:
    """Ukuran batch backfill (default 200, batas aman 1..5000)."""
    return _int_env(env, "ALFA_MEMORY_BACKFILL_BATCH", 200, 1, 5000)


def recall_items(env: Mapping[str, str] | None = None) -> int:
    """Maks item recall (default 8, batas 1..50)."""
    return _int_env(env, "ALFA_MEMORY_RECALL_ITEMS", 8, 1, 50)


def recall_tokens(env: Mapping[str, str] | None = None) -> int:
    """Budget token recall (default 1200, batas 128..8000)."""
    return _int_env(env, "ALFA_MEMORY_RECALL_TOKENS", 1200, 128, 8000)


def recall_halflife_days(env: Mapping[str, str] | None = None) -> int:
    """Half-life recency dalam hari (default 30, batas 1..3650)."""
    return _int_env(env, "ALFA_MEMORY_RECALL_HALFLIFE_DAYS", 30, 1, 3650)


def shadow_sample(env: Mapping[str, str] | None = None) -> float:
    """Fraksi giliran untuk shadow (default 0.1, batas 0..1)."""
    raw = _text(env, "ALFA_MEMORY_SHADOW_SAMPLE")
    if not raw:
        return 0.1
    try:
        value = float(raw)
    except ValueError:
        logger.warning("ALFA_MEMORY_SHADOW_SAMPLE=%r bukan angka; memakai 0.1", raw)
        return 0.1
    return max(0.0, min(1.0, value))


def revisions_keep(env: Mapping[str, str] | None = None) -> int:
    """Revisi per key_topic (default 20, batas 1..1000)."""
    return _int_env(env, "ALFA_MEMORY_REVISIONS_KEEP", 20, 1, 1000)


def revisions_days(env: Mapping[str, str] | None = None) -> int:
    """Retensi revisi dalam hari (default 365, batas 1..3650)."""
    return _int_env(env, "ALFA_MEMORY_REVISIONS_DAYS", 365, 1, 3650)
