"""Backfill sidecar Memory v2 dari tabel lama secara idempoten.

Backfill hanya menulis ``memory_meta`` (dan tidak pernah mengubah tabel
sumber). Progres resume dihitung dari ``MAX(source_id)`` yang sudah ada di
``memory_meta`` per ``source_table``, sehingga aman dijalankan berulang.
"""

from __future__ import annotations

import os
import sqlite3
import time
from dataclasses import asdict, dataclass
from typing import Any

from alfa.memory.config import backfill_batch
from alfa.memory.schema import (
    SOURCE_TABLES,
    connect_memory_db,
    connect_memory_db_readonly,
    ensure_memory_schema,
    resolve_memory_db_path,
    table_exists,
)

_META_TABLE = "memory_meta"


@dataclass(frozen=True)
class TableBackfill:
    """Hasil backfill untuk satu tabel sumber."""

    source_table: str
    scanned: int = 0
    inserted: int = 0
    existing: int = 0
    last_id: int = 0
    repaired: int = 0
    missing_table: bool = False


@dataclass(frozen=True)
class BackfillReport:
    """Ringkasan satu putaran backfill."""

    dry_run: bool
    resume: bool
    limit: int | None
    batch: int
    tables: tuple[TableBackfill, ...]
    before_counts: dict[str, int]
    after_counts: dict[str, int]
    integrity: str | None
    duration_ms: int

    @property
    def inserted(self) -> int:
        return sum(table.inserted for table in self.tables)

    @property
    def repaired(self) -> int:
        return sum(table.repaired for table in self.tables)

    def as_dict(self) -> dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "resume": self.resume,
            "limit": self.limit,
            "batch": self.batch,
            "duration_ms": self.duration_ms,
            "integrity": self.integrity,
            "inserted": self.inserted,
            "repaired": self.repaired,
            "before_counts": self.before_counts,
            "after_counts": self.after_counts,
            "tables": [asdict(table) for table in self.tables],
        }


def _source_counts(conn: sqlite3.Connection) -> dict[str, int]:
    counts: dict[str, int] = {}
    for table in SOURCE_TABLES:
        if table_exists(conn, table):
            row = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()  # nosec B608
            counts[table] = int(row[0]) if row is not None else 0
        else:
            counts[table] = 0
    return counts


def _max_meta_id(conn: sqlite3.Connection, table: str) -> int:
    row = conn.execute(
        "SELECT MAX(source_id) FROM memory_meta WHERE source_table = ?",
        (table,),
    ).fetchone()
    return int(row[0]) if row is not None and row[0] is not None else 0


def _existing_ids(
    conn: sqlite3.Connection,
    table: str,
    low: int,
    high: int,
    *,
    schema_present: bool,
) -> set[int]:
    if not schema_present:
        return set()
    rows = conn.execute(
        "SELECT source_id FROM memory_meta "
        "WHERE source_table = ? AND source_id BETWEEN ? AND ?",
        (table, low, high),
    ).fetchall()
    return {int(row[0]) for row in rows}


def _repair_table(
    conn: sqlite3.Connection, table: str, *, dry_run: bool, schema_present: bool
) -> int:
    """Hitung/hapus ``memory_meta`` yatim untuk satu tabel sumber."""
    if not schema_present:
        return 0
    where = (
        f"FROM memory_meta m WHERE m.source_table = ? AND NOT EXISTS "  # nosec B608
        f"(SELECT 1 FROM {table} s WHERE s.id = m.source_id)"
    )
    row = conn.execute(f"SELECT COUNT(*) {where}", (table,)).fetchone()
    count = int(row[0]) if row is not None else 0
    if count and not dry_run:
        conn.execute(
            f"DELETE FROM memory_meta WHERE memory_meta.source_table = ? "  # nosec B608
            f"AND NOT EXISTS (SELECT 1 FROM {table} s "
            f"WHERE s.id = memory_meta.source_id)",
            (table,),
        )
        conn.commit()
    return count


def _scan_table(
    conn: sqlite3.Connection,
    table: str,
    *,
    dry_run: bool,
    resume: bool,
    limit: int | None,
    batch: int,
    schema_present: bool,
) -> TableBackfill:
    if not table_exists(conn, table):
        return TableBackfill(source_table=table, missing_table=True)

    cursor_id = _max_meta_id(conn, table) if resume and schema_present else 0
    scanned = inserted = existing = 0
    last_id = cursor_id

    while limit is None or scanned < limit:
        size = batch if limit is None else min(batch, limit - scanned)
        if size <= 0:
            break
        rows = conn.execute(
            f"SELECT id, user_id FROM {table} WHERE id > ? ORDER BY id LIMIT ?",  # nosec B608
            (cursor_id, size),
        ).fetchall()
        if not rows:
            break

        ids = [int(row["id"]) for row in rows]
        cursor_id = ids[-1]
        last_id = cursor_id
        scanned += len(rows)

        found = _existing_ids(
            conn,
            table,
            ids[0],
            ids[-1],
            schema_present=schema_present,
        )
        missing = [
            (table, int(row["id"]), int(row["user_id"]))
            for row in rows
            if int(row["id"]) not in found
        ]
        existing += len(rows) - len(missing)
        inserted += len(missing)

        if missing and not dry_run:
            conn.executemany(
                "INSERT OR IGNORE INTO memory_meta "
                "(source_table, source_id, user_id) VALUES (?, ?, ?)",
                missing,
            )
            conn.commit()

        if len(rows) < size:
            break

    return TableBackfill(
        source_table=table,
        scanned=scanned,
        inserted=inserted,
        existing=existing,
        last_id=last_id,
    )


def backfill_memory(
    db_path: str | None = None,
    *,
    dry_run: bool = False,
    limit: int | None = None,
    resume: bool = False,
    repair: bool = False,
    batch: int | None = None,
) -> BackfillReport:
    """Backfill ``memory_meta`` dari seluruh tabel sumber.

    Args:
        db_path: Path DB; ``None`` memakai resolver tunggal.
        dry_run: Hitung tanpa menulis/membuat skema.
        limit: Maks baris dipindai per tabel sumber (``None`` = semua).
        resume: Mulai setelah ``MAX(source_id)`` yang sudah ada di sidecar.
        repair: Hapus ``memory_meta`` yatim sebelum memindai.
        batch: Ukuran batch; default dari ``ALFA_MEMORY_BACKFILL_BATCH``.
    """
    started = time.perf_counter()
    size = max(1, int(batch if batch is not None else backfill_batch()))
    cap = None if limit is None else max(0, int(limit))
    path = resolve_memory_db_path(db_path)

    if dry_run and not os.path.exists(path):
        return BackfillReport(
            dry_run=True,
            resume=resume,
            limit=cap,
            batch=size,
            tables=tuple(
                TableBackfill(source_table=table, missing_table=True)
                for table in SOURCE_TABLES
            ),
            before_counts={table: 0 for table in SOURCE_TABLES},
            after_counts={table: 0 for table in SOURCE_TABLES},
            integrity=None,
            duration_ms=int((time.perf_counter() - started) * 1000),
        )

    if not dry_run:
        ensure_memory_schema(path)

    conn = (
        connect_memory_db_readonly(path) if dry_run else connect_memory_db(path)
    )
    try:
        schema_present = table_exists(conn, _META_TABLE)
        before = _source_counts(conn)
        tables: list[TableBackfill] = []

        for table in SOURCE_TABLES:
            repaired = 0
            if repair and table_exists(conn, table):
                repaired = _repair_table(
                    conn, table, dry_run=dry_run, schema_present=schema_present
                )
            result = _scan_table(
                conn,
                table,
                dry_run=dry_run,
                resume=resume,
                limit=cap,
                batch=size,
                schema_present=schema_present,
            )
            tables.append(
                TableBackfill(
                    source_table=result.source_table,
                    scanned=result.scanned,
                    inserted=result.inserted,
                    existing=result.existing,
                    last_id=result.last_id,
                    repaired=repaired,
                    missing_table=result.missing_table,
                )
            )

        after = _source_counts(conn)
        integrity = None
        if not dry_run:
            row = conn.execute("PRAGMA integrity_check").fetchone()
            integrity = str(row[0]) if row is not None else "unknown"

        return BackfillReport(
            dry_run=dry_run,
            resume=resume,
            limit=cap,
            batch=size,
            tables=tuple(tables),
            before_counts=before,
            after_counts=after,
            integrity=integrity,
            duration_ms=int((time.perf_counter() - started) * 1000),
        )
    finally:
        conn.close()
