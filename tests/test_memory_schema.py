"""Tes skema sidecar Memory v2 (aditif, lazy, dan read-only untuk status)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from alfa.memory.backfill import backfill_memory
from alfa.memory.schema import ensure_memory_schema, memory_status


def _names(path: Path, kind: str) -> set[str]:
    with sqlite3.connect(path) as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = ?", (kind,)
        ).fetchall()
    return {str(row[0]) for row in rows}


def test_ensure_memory_schema_creates_tables_and_indexes(tmp_path):
    path = tmp_path / "memory.db"

    ensure_memory_schema(str(path))
    ensure_memory_schema(str(path))  # idempoten

    tables = _names(path, "table")
    indexes = _names(path, "index")
    assert {"memory_meta", "memory_revisions"} <= tables
    assert {"idx_mm_user_status", "idx_mm_user_used", "idx_mr_user_topic"} <= indexes

    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM memory_meta").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM memory_revisions").fetchone()[0] == 0


def test_memory_meta_columns_match_contract(tmp_path):
    path = tmp_path / "memory.db"
    ensure_memory_schema(str(path))

    with sqlite3.connect(path) as conn:
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(memory_meta)").fetchall()
        }
        revision_columns = {
            row[1]
            for row in conn.execute("PRAGMA table_info(memory_revisions)").fetchall()
        }

    assert columns == {
        "source_table",
        "source_id",
        "user_id",
        "sensitivity",
        "importance",
        "confidence",
        "pinned",
        "status",
        "use_count",
        "last_used_at",
        "valid_from",
        "valid_until",
        "superseded_by_table",
        "superseded_by_id",
        "metadata_json",
        "created_at",
        "updated_at",
    }
    assert revision_columns == {
        "id",
        "user_id",
        "source_table",
        "source_id",
        "key_topic",
        "category",
        "content",
        "content_hash",
        "replaced_at",
        "reason",
    }


def test_ensure_schema_does_not_change_source_tables(tmp_path):
    path = tmp_path / "memory.db"
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE knowledge_memory (id INTEGER PRIMARY KEY, user_id INTEGER)"
        )
        conn.execute("INSERT INTO knowledge_memory (id, user_id) VALUES (1, 7)")

    ensure_memory_schema(str(path))

    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM knowledge_memory").fetchone()[0] == 1
        assert conn.execute("SELECT user_id FROM knowledge_memory").fetchone()[0] == 7


def test_memory_status_missing_db_does_not_create_file(tmp_path):
    path = tmp_path / "belum-ada.db"

    payload = memory_status(str(path), env={})

    assert payload["schema"] is False
    assert payload["memory_v2"] == "off"
    assert payload["meta_rows"] == 0
    assert path.exists() is False


def test_memory_status_empty_db_reports_no_schema(tmp_path):
    path = tmp_path / "kosong.db"
    sqlite3.connect(path).close()

    payload = memory_status(str(path), env={})

    assert payload["schema"] is False
    assert all(count == 0 for count in payload["source_tables"].values())
    assert payload["revision_rows"] == 0


def test_memory_status_reports_counts_and_orphans(tmp_path):
    path = tmp_path / "memory.db"
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE knowledge_memory (id INTEGER PRIMARY KEY, user_id INTEGER)"
        )
        conn.executemany(
            "INSERT INTO knowledge_memory (user_id) VALUES (?)", [(10,), (10,)]
        )

    backfill_memory(str(path))
    with sqlite3.connect(path) as conn:
        conn.execute(
            "INSERT INTO memory_meta (source_table, source_id, user_id) "
            "VALUES ('knowledge_memory', 999, 10)"
        )

    payload = memory_status(str(path), env={"ALFA_MEMORY_V2": "shadow"})

    assert payload["schema"] is True
    assert payload["memory_v2"] == "shadow"
    assert payload["source_tables"]["knowledge_memory"] == 2
    assert payload["meta_by_table"]["knowledge_memory"] == 3
    assert payload["meta_rows"] == 3
    assert payload["orphans"]["knowledge_memory"] == 1
    assert payload["revision_rows"] == 0
    assert payload["db_path"] == str(path)
