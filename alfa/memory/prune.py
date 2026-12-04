"""Pemangkasan revisi Memory v2 (manual, tidak dipanggil runtime).

Retensi mengikuti RFC-003: simpan ``ALFA_MEMORY_REVISIONS_KEEP`` revisi
terbaru per ``(user_id, key_topic)`` dan buang baris yang lebih tua dari
``ALFA_MEMORY_REVISIONS_DAYS``. Tidak ada pemanggilan otomatis saat write;
operator menjalankannya lewat ``alfa memory prune``.
"""

from __future__ import annotations

import os
import sqlite3
import time
from dataclasses import asdict, dataclass
from typing import Any

from alfa.memory import config
from alfa.memory.schema import (
    connect_memory_db,
    connect_memory_db_readonly,
    resolve_memory_db_path,
    table_exists,
)

_DELETE_BATCH = 500


@dataclass(frozen=True)
class PruneReport:
    """Ringkasan satu operasi prune (aman dicetak sebagai JSON)."""

    schema: bool
    dry_run: bool
    keep: int
    days: int
    db_path: str
    revisions_before: int
    expired: int
    overflow: int
    deleted: int
    revisions_after: int
    duration_ms: float

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, int(value)))


def _candidate_ids(
    conn: sqlite3.Connection, *, keep: int, days: int
) -> tuple[set[int], set[int]]:
    """ID revisi kedaluwarsa dan ID yang melebihi kuota per key_topic."""
    expired = {
        int(row[0])
        for row in conn.execute(
            "SELECT id FROM memory_revisions "
            "WHERE replaced_at < datetime('now', ?)",
            (f"-{days} days",),
        )
    }
    overflow = {
        int(row[0])
        for row in conn.execute(
            "SELECT id FROM ("
            "  SELECT id, ROW_NUMBER() OVER ("
            "    PARTITION BY user_id, key_topic "
            "    ORDER BY replaced_at DESC, id DESC"
            "  ) AS rn FROM memory_revisions"
            ") WHERE rn > ?",
            (keep,),
        )
    }
    return expired, overflow


def _report(
    *,
    schema: bool,
    dry_run: bool,
    keep: int,
    days: int,
    path: str,
    before: int,
    expired: int,
    overflow: int,
    after: int,
    started: float,
) -> PruneReport:
    return PruneReport(
        schema=schema,
        dry_run=dry_run,
        keep=keep,
        days=days,
        db_path=path,
        revisions_before=before,
        expired=expired,
        overflow=overflow,
        deleted=max(0, before - after),
        revisions_after=after,
        duration_ms=round((time.perf_counter() - started) * 1000, 2),
    )


def prune_revisions(
    *,
    dry_run: bool = False,
    keep: int | None = None,
    days: int | None = None,
    db_path: str | None = None,
) -> PruneReport:
    """Pangkas revisi lama/berlebih; tidak membuat skema bila belum ada."""
    started = time.perf_counter()
    resolved_keep = _clamp(
        keep if keep is not None else config.revisions_keep(), 1, 1000
    )
    resolved_days = _clamp(
        days if days is not None else config.revisions_days(), 1, 3650
    )
    path = resolve_memory_db_path(db_path)
    if not os.path.exists(path):
        return _report(
            schema=False,
            dry_run=dry_run,
            keep=resolved_keep,
            days=resolved_days,
            path=path,
            before=0,
            expired=0,
            overflow=0,
            after=0,
            started=started,
        )

    if dry_run:
        conn = connect_memory_db_readonly(path)
        try:
            if not table_exists(conn, "memory_revisions"):
                return _report(
                    schema=False,
                    dry_run=True,
                    keep=resolved_keep,
                    days=resolved_days,
                    path=path,
                    before=0,
                    expired=0,
                    overflow=0,
                    after=0,
                    started=started,
                )
            before = int(
                conn.execute("SELECT COUNT(*) FROM memory_revisions").fetchone()[0]
            )
            expired, overflow = _candidate_ids(
                conn, keep=resolved_keep, days=resolved_days
            )
            overflow_only = overflow - expired
            removed = len(expired | overflow)
            return _report(
                schema=True,
                dry_run=True,
                keep=resolved_keep,
                days=resolved_days,
                path=path,
                before=before,
                expired=len(expired),
                overflow=len(overflow_only),
                after=max(0, before - removed),
                started=started,
            )
        finally:
            conn.close()

    conn = connect_memory_db(path)
    try:
        if not table_exists(conn, "memory_revisions"):
            return _report(
                schema=False,
                dry_run=False,
                keep=resolved_keep,
                days=resolved_days,
                path=path,
                before=0,
                expired=0,
                overflow=0,
                after=0,
                started=started,
            )
        before = int(
            conn.execute("SELECT COUNT(*) FROM memory_revisions").fetchone()[0]
        )
        expired, overflow = _candidate_ids(
            conn, keep=resolved_keep, days=resolved_days
        )
        overflow_only = overflow - expired
        target_ids = sorted(expired | overflow)
        for start in range(0, len(target_ids), _DELETE_BATCH):
            chunk = target_ids[start : start + _DELETE_BATCH]
            placeholders = ",".join("?" for _ in chunk)
            conn.execute(
                f"DELETE FROM memory_revisions WHERE id IN ({placeholders})",  # nosec B608 - placeholder-generated
                chunk,
            )
        if target_ids:
            conn.commit()
        after = int(
            conn.execute("SELECT COUNT(*) FROM memory_revisions").fetchone()[0]
        )
        return _report(
            schema=True,
            dry_run=False,
            keep=resolved_keep,
            days=resolved_days,
            path=path,
            before=before,
            expired=len(expired),
            overflow=len(overflow_only),
            after=after,
            started=started,
        )
    finally:
        conn.close()
