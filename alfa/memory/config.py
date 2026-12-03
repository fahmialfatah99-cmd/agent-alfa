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
