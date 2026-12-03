"""Tes backfill idempoten sidecar Memory v2."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from alfa.memory.backfill import backfill_memory


def _seed(
    path: Path,
    *,
    facts: int = 3,
    chunks: int = 2,
    entities: int = 1,
    relations: int = 2,
) -> None:
    with sqlite3.connect(path) as conn:
        conn.executescript(
            """
            CREATE TABLE knowledge_memory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                category TEXT DEFAULT 'general',
                key_topic TEXT NOT NULL,
                content TEXT NOT NULL,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE vector_knowledge_embeddings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                doc_title TEXT NOT NULL,
                chunk_index INTEGER NOT NULL,
                chunk_text TEXT NOT NULL,
                embedding_json TEXT NOT NULL
            );
            CREATE TABLE graph_entities (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                source_doc TEXT NOT NULL
            );
            CREATE TABLE graph_relations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                source_entity TEXT NOT NULL,
                relation TEXT NOT NULL,
                target_entity TEXT NOT NULL,
                source_doc TEXT NOT NULL
            );
            """
        )
        conn.executemany(
            "INSERT INTO knowledge_memory (user_id, key_topic, content) "
            "VALUES (?, ?, ?)",
            [(10, f"topik-{i}", f"fakta {i}") for i in range(facts)],
        )
        conn.executemany(
            "INSERT INTO vector_knowledge_embeddings "
            "(user_id, doc_title, chunk_index, chunk_text, embedding_json) "
            "VALUES (?, ?, ?, ?, '[]')",
            [(10, "dokumen", i, f"chunk {i}") for i in range(chunks)],
        )
        conn.executemany(
            "INSERT INTO graph_entities (user_id, name, source_doc) VALUES (?, ?, ?)",
            [(10, f"entitas-{i}", "dokumen") for i in range(entities)],
        )
        conn.executemany(
            "INSERT INTO graph_relations "
            "(user_id, source_entity, relation, target_entity, source_doc) "
            "VALUES (?, ?, 'terkait', ?, 'dokumen')",
            [(10, f"a-{i}", f"b-{i}") for i in range(relations)],
        )


def _meta_counts(path: Path) -> dict[str, int]:
    with sqlite3.connect(path) as conn:
        rows = conn.execute(
            "SELECT source_table, COUNT(*) FROM memory_meta GROUP BY source_table"
        ).fetchall()
    return {str(table): int(count) for table, count in rows}


def _tables(path: Path) -> set[str]:
    with sqlite3.connect(path) as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    return {str(row[0]) for row in rows}


def test_backfill_inserts_sidecar_for_all_sources(tmp_path):
    path = tmp_path / "memory.db"
    _seed(path)

    report = backfill_memory(str(path), batch=2)

    assert report.inserted == 8
    assert report.repaired == 0
    assert report.integrity == "ok"
    assert report.before_counts == report.after_counts
    assert _meta_counts(path) == {
        "knowledge_memory": 3,
        "vector_knowledge_embeddings": 2,
        "graph_entities": 1,
        "graph_relations": 2,
    }
    with sqlite3.connect(path) as conn:
        users = {
            int(row[0])
            for row in conn.execute("SELECT DISTINCT user_id FROM memory_meta")
        }
        assert users == {10}
        assert conn.execute("SELECT COUNT(*) FROM memory_revisions").fetchone()[0] == 0


def test_backfill_is_idempotent(tmp_path):
    path = tmp_path / "memory.db"
    _seed(path)

    first = backfill_memory(str(path))
    second = backfill_memory(str(path))

    assert first.inserted == 8
    assert second.inserted == 0
    assert sum(table.existing for table in second.tables) == 8
    assert second.before_counts == second.after_counts
    assert _meta_counts(path) == {
        "knowledge_memory": 3,
        "vector_knowledge_embeddings": 2,
        "graph_entities": 1,
        "graph_relations": 2,
    }


def test_dry_run_does_not_create_schema_or_rows(tmp_path):
    path = tmp_path / "memory.db"
    _seed(path)

    report = backfill_memory(str(path), dry_run=True)

    assert report.inserted == 8
    assert report.integrity is None
    assert "memory_meta" not in _tables(path)
    assert "memory_revisions" not in _tables(path)
    assert report.before_counts == report.after_counts


def test_dry_run_missing_db_does_not_create_file(tmp_path):
    path = tmp_path / "belum-ada.db"

    report = backfill_memory(str(path), dry_run=True)

    assert report.inserted == 0
    assert all(table.missing_table for table in report.tables)
    assert path.exists() is False


def test_limit_then_resume_continues_from_last_id(tmp_path):
    path = tmp_path / "memory.db"
    _seed(path, facts=5, chunks=0, entities=0, relations=0)

    first = backfill_memory(str(path), limit=2)
    assert first.tables[0].scanned == 2
    assert _meta_counts(path)["knowledge_memory"] == 2

    second = backfill_memory(str(path), limit=2, resume=True)
    assert second.tables[0].scanned == 2
    assert _meta_counts(path)["knowledge_memory"] == 4

    third = backfill_memory(str(path), resume=True)
    assert third.tables[0].scanned == 1
    assert _meta_counts(path)["knowledge_memory"] == 5

    repeat = backfill_memory(str(path), limit=2)
    assert repeat.tables[0].existing == 2
    assert repeat.inserted == 0


def test_repair_removes_orphans_but_keeps_revisions(tmp_path):
    path = tmp_path / "memory.db"
    _seed(path, facts=2, chunks=0, entities=0, relations=0)
    backfill_memory(str(path))
    with sqlite3.connect(path) as conn:
        conn.execute("DELETE FROM knowledge_memory WHERE id = 1")
        conn.execute(
            "INSERT INTO memory_revisions "
            "(user_id, source_table, source_id, key_topic, category, content, "
            "content_hash) VALUES (10, 'knowledge_memory', 1, 'topik', "
            "'general', 'lama', 'hash')"
        )

    report = backfill_memory(str(path), repair=True)

    assert report.repaired == 1
    assert _meta_counts(path)["knowledge_memory"] == 1
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM memory_revisions").fetchone()[0] == 1


def test_repair_dry_run_reports_without_deleting(tmp_path):
    path = tmp_path / "memory.db"
    _seed(path, facts=2, chunks=0, entities=0, relations=0)
    backfill_memory(str(path))
    with sqlite3.connect(path) as conn:
        conn.execute("DELETE FROM knowledge_memory WHERE id = 1")

    report = backfill_memory(str(path), repair=True, dry_run=True)

    assert report.repaired == 1
    assert _meta_counts(path)["knowledge_memory"] == 2


def test_missing_source_tables_are_skipped(tmp_path):
    path = tmp_path / "kosong.db"
    sqlite3.connect(path).close()

    report = backfill_memory(str(path))

    assert report.inserted == 0
    assert all(table.missing_table for table in report.tables)
    assert {"memory_meta", "memory_revisions"} <= _tables(path)


def test_zero_limit_only_creates_schema(tmp_path):
    path = tmp_path / "memory.db"
    _seed(path, facts=3, chunks=0, entities=0, relations=0)

    report = backfill_memory(str(path), limit=0)

    assert report.inserted == 0
    assert report.tables[0].scanned == 0
    assert "memory_meta" in _tables(path)
