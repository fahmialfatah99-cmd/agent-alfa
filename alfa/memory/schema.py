"""Skema sidecar Memory v2 (aditif dan idempoten).

Tabel lama (``knowledge_memory``, ``vector_knowledge_embeddings``,
``graph_entities``, ``graph_relations``) tetap menjadi sumber kebenaran.
Modul ini hanya membuat dua tabel sidecar:

- ``memory_meta``: status, sensitivitas, importance, pin, usage, provenance;
- ``memory_revisions``: riwayat revisi fakta.

Skema dibuat *lazy*: hanya saat backfill/CLI dipanggil atau saat runtime
Memory v2 aktif (tahap berikutnya). ``alfa doctor`` dan status read-only
tidak membuat tabel apa pun.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Mapping
from typing import Any, Final

from alfa.memory.config import memory_mode

SOURCE_TABLES: Final[tuple[str, ...]] = (
    "knowledge_memory",
    "vector_knowledge_embeddings",
    "graph_entities",
    "graph_relations",
)

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS memory_meta (
    source_table TEXT NOT NULL,
    source_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    sensitivity TEXT NOT NULL DEFAULT 'normal',
    importance REAL NOT NULL DEFAULT 0.5,
    confidence REAL NOT NULL DEFAULT 1.0,
    pinned INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    use_count INTEGER NOT NULL DEFAULT 0,
    last_used_at DATETIME,
    valid_from DATETIME DEFAULT CURRENT_TIMESTAMP,
    valid_until DATETIME,
    superseded_by_table TEXT,
    superseded_by_id INTEGER,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (source_table, source_id)
);
CREATE INDEX IF NOT EXISTS idx_mm_user_status
    ON memory_meta(user_id, status, sensitivity);
CREATE INDEX IF NOT EXISTS idx_mm_user_used
    ON memory_meta(user_id, last_used_at);

CREATE TABLE IF NOT EXISTS memory_revisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    source_table TEXT NOT NULL,
    source_id INTEGER NOT NULL,
    key_topic TEXT NOT NULL,
    category TEXT NOT NULL,
    content TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    replaced_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    reason TEXT NOT NULL DEFAULT 'update'
);
CREATE INDEX IF NOT EXISTS idx_mr_user_topic
    ON memory_revisions(user_id, key_topic, replaced_at);
"""


def resolve_memory_db_path(db_path: str | None = None) -> str:
    """Resolusi path DB lewat resolver tunggal (``ALFA_DB_PATH`` > ``DATABASE_URL``)."""
    if db_path:
        return db_path
    from alfa.core.db.paths import resolve_db_path

    return resolve_db_path()


def connect_memory_db(db_path: str | None = None) -> sqlite3.Connection:
    """Koneksi SQLite dengan pengaturan aman untuk backfill batch."""
    conn = sqlite3.connect(resolve_memory_db_path(db_path), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    return conn


def connect_memory_db_readonly(db_path: str | None = None) -> sqlite3.Connection:
    """Koneksi read-only untuk status/dry-run (tidak mengubah journal mode)."""
    conn = sqlite3.connect(resolve_memory_db_path(db_path), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000;")
    conn.execute("PRAGMA query_only = ON;")
    return conn


def ensure_memory_schema(db_path: str | None = None) -> None:
    """Buat tabel/index sidecar bila belum ada. Tidak menyentuh tabel lama."""
    conn = connect_memory_db(db_path)
    try:
        conn.executescript(_SCHEMA_SQL)
        conn.commit()
    finally:
        conn.close()


def table_exists(conn: sqlite3.Connection, name: str) -> bool:
    """True bila tabel bernama ``name`` ada di database."""
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (name,),
    ).fetchone()
    return row is not None


def _count(conn: sqlite3.Connection, table: str) -> int:
    # Nama tabel hanya berasal dari allowlist SOURCE_TABLES/konstanta internal.
    row = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()  # nosec B608
    return int(row[0]) if row is not None else 0


def _orphan_count(conn: sqlite3.Connection, table: str) -> int:
    """Jumlah baris ``memory_meta`` yang sumbernya sudah tidak ada."""
    row = conn.execute(
        f"SELECT COUNT(*) FROM memory_meta m "  # nosec B608 — table dari allowlist
        f"WHERE m.source_table = ? AND NOT EXISTS "
        f"(SELECT 1 FROM {table} s WHERE s.id = m.source_id)",
        (table,),
    ).fetchone()
    return int(row[0]) if row is not None else 0


def memory_status(
    db_path: str | None = None,
    *,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Ringkasan read-only skema dan jumlah baris Memory v2."""
    path = resolve_memory_db_path(db_path)
    mode = memory_mode(env)
    source_counts = {table: 0 for table in SOURCE_TABLES}
    meta_by_table = {table: 0 for table in SOURCE_TABLES}
    orphans = {table: 0 for table in SOURCE_TABLES}
    meta_rows = 0
    revision_rows = 0
    schema_present = False

    if os.path.exists(path):
        conn = connect_memory_db_readonly(path)
        try:
            schema_present = table_exists(conn, "memory_meta") and table_exists(
                conn, "memory_revisions"
            )
            for table in SOURCE_TABLES:
                if table_exists(conn, table):
                    source_counts[table] = _count(conn, table)
            if schema_present:
                meta_rows = _count(conn, "memory_meta")
                revision_rows = _count(conn, "memory_revisions")
                for table in SOURCE_TABLES:
                    if table_exists(conn, table):
                        orphans[table] = _orphan_count(conn, table)
                rows = conn.execute(
                    "SELECT source_table, COUNT(*) FROM memory_meta "
                    "GROUP BY source_table"
                ).fetchall()
                for row in rows:
                    if row[0] in meta_by_table:
                        meta_by_table[str(row[0])] = int(row[1])
        finally:
            conn.close()

    return {
        "db_path": path,
        "schema": schema_present,
        "memory_v2": mode,
        "source_tables": source_counts,
        "meta_by_table": meta_by_table,
        "meta_rows": meta_rows,
        "revision_rows": revision_rows,
        "orphans": orphans,
    }
