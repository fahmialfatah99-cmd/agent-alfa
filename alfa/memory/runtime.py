"""Integrasi Memory v2 ke satu giliran chat (M3).

Modul ini adalah satu-satunya jembatan async antara runtime bot dan
``alfa.memory.api``. Semua fungsi no-op saat ``ALFA_MEMORY_V2=off`` sehingga
jalur 7.0 tidak berubah dan tabel sidecar tidak pernah dibuat dari sini.

- ``on``     : recall dijalankan di thread terpisah; kegagalan/timeout
  mengembalikan ``None`` agar pemanggil memakai jalur legacy.
- ``shadow`` : legacy tetap dipakai; perbandingan dijadwalkan sebagai task
  latar dengan sampling, tidak pernah menggagalkan giliran.
- ``off``    : tidak ada impor API, tidak ada query, tidak ada task.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from collections.abc import Iterable, Mapping
from typing import Any

from alfa.memory import api, config

logger = logging.getLogger("Memory.Runtime")

#: Timeout recall agar satu giliran tidak pernah tertahan lama.
RECALL_TIMEOUT_SECONDS = 2.5

_RUNTIME_ERR = (
    ImportError,
    OSError,
    sqlite3.Error,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    RuntimeError,
)
_RECALL_ERR = (TimeoutError, *_RUNTIME_ERR)

_shadow_tasks: set[asyncio.Task[Any]] = set()


def mode(env: Mapping[str, str] | None = None) -> str:
    """Mode Memory v2 aktif (``off``/``shadow``/``on``)."""
    return config.memory_mode(env)


async def recall_for_turn(
    user_id: int,
    query: str,
    *,
    env: Mapping[str, str] | None = None,
    timeout: float = RECALL_TIMEOUT_SECONDS,
) -> api.RecallResult | None:
    """Recall v2 untuk giliran ini, atau ``None`` bila legacy harus dipakai.

    Hanya aktif pada mode ``on``. Kegagalan apa pun (termasuk timeout)
    ditelan dengan log ringkas tanpa isi memori/query.
    """
    if config.memory_mode(env) != "on":
        return None
    if not (query or "").strip():
        return None

    started = time.perf_counter()
    try:
        result = await asyncio.wait_for(
            asyncio.to_thread(api.recall, user_id, query),
            timeout=max(0.1, float(timeout)),
        )
    except _RECALL_ERR as exc:
        logger.warning(
            "memory_v2_recall gagal (%s); memakai legacy", type(exc).__name__
        )
        return None

    logger.debug(
        "memory_v2_recall items=%d degraded=%d latency_ms=%.0f",
        len(getattr(result, "items", ())),
        int(getattr(result, "degraded", True)),
        (time.perf_counter() - started) * 1000,
    )
    return result


def schedule_shadow_compare(
    user_id: int,
    query: str,
    legacy_items: Iterable[Mapping[str, Any]],
    *,
    env: Mapping[str, str] | None = None,
) -> asyncio.Task[Any] | None:
    """Jadwalkan perbandingan shadow di latar; ``None`` bila tidak relevan.

    Tidak pernah raise: kegagalan penjadwalan hanya menghasilkan ``None``.
    """
    if config.memory_mode(env) != "shadow":
        return None
    if not api.shadow_sampled(env):
        return None
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None

    snapshot = list(legacy_items)
    task = loop.create_task(_shadow_job(user_id, query, snapshot, env))
    _shadow_tasks.add(task)
    task.add_done_callback(_shadow_done)
    return task


def _shadow_done(task: asyncio.Task[Any]) -> None:
    """Lepas task selesai dan catat kegagalan tak terduga (tanpa isi)."""
    _shadow_tasks.discard(task)
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.warning(
            "memory_v2_shadow task gagal (%s); diabaikan", type(exc).__name__
        )


async def _shadow_job(
    user_id: int,
    query: str,
    legacy_items: list[Mapping[str, Any]],
    env: Mapping[str, str] | None,
) -> None:
    try:
        await asyncio.to_thread(
            api.shadow_compare,
            user_id,
            query,
            legacy_items,
            env=env,
        )
    except _RUNTIME_ERR as exc:
        logger.warning(
            "memory_v2_shadow gagal (%s); diabaikan", type(exc).__name__
        )


async def wait_shadow_tasks() -> None:
    """Tunggu semua task shadow aktif (dipakai tes dan shutdown rapi)."""
    tasks = list(_shadow_tasks)
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
