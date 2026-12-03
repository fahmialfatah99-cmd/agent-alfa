"""Tes API Memory v2: recall, remember, forget, health, dan shadow."""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from alfa.memory import api, vector
from alfa.memory.schema import ensure_memory_schema


@pytest.fixture
def memory_db(tmp_path, monkeypatch):
    path = tmp_path / "memory.db"
    monkeypatch.setenv("ALFA_DB_PATH", str(path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("ALFA_MEMORY_V2", "on")
    monkeypatch.delenv("ALFA_LOCAL_FIRST", raising=False)
    monkeypatch.setattr(vector, "semantic_search", lambda **_: [])

    with sqlite3.connect(path) as conn:
        conn.executescript(
            """
            CREATE TABLE knowledge_memory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                category TEXT DEFAULT 'general',
                key_topic TEXT NOT NULL,
                content TEXT NOT NULL,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(user_id, key_topic)
            );
            CREATE TABLE vector_knowledge_embeddings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                doc_title TEXT NOT NULL,
                chunk_index INTEGER NOT NULL,
                chunk_text TEXT NOT NULL,
                embedding_json TEXT NOT NULL,
                category TEXT DEFAULT 'general',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
    ensure_memory_schema(str(path))
    return path


def _count(path: Path, table: str) -> int:
    with sqlite3.connect(path) as conn:
        return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


def test_remember_writes_fact_and_sidecar(memory_db):
    hit = api.remember(
        1,
        "Warna Favorit",
        "Biru",
        category="preference",
        source="reflection",
        db_path=str(memory_db),
    )

    assert hit.source == "fact"
    assert hit.title == "warna favorit"
    with sqlite3.connect(memory_db) as conn:
        fact = conn.execute(
            "SELECT id, category, content FROM knowledge_memory"
        ).fetchone()
        meta = conn.execute(
            "SELECT source_id, sensitivity, importance, status, metadata_json "
            "FROM memory_meta"
        ).fetchone()
        assert fact == (hit.source_id, "preference", "Biru")
        assert meta[:4] == (hit.source_id, "normal", 0.7, "active")
        assert '"source": "reflection"' in meta[4]
    assert _count(memory_db, "memory_revisions") == 0


def test_remember_adds_revision_only_when_content_changes(memory_db):
    api.remember(1, "kunci", "satu", db_path=str(memory_db))
    api.remember(1, "kunci", "dua", db_path=str(memory_db))
    api.remember(1, "kunci", "dua", db_path=str(memory_db))

    with sqlite3.connect(memory_db) as conn:
        rows = conn.execute(
            "SELECT content, reason FROM memory_revisions"
        ).fetchall()
        content = conn.execute("SELECT content FROM knowledge_memory").fetchone()[0]
    assert rows == [("satu", "update")]
    assert content == "dua"
    assert _count(memory_db, "memory_meta") == 1


def test_remember_validates_input(memory_db):
    with pytest.raises(api.EmptyMemoryError):
        api.remember(1, "", "isi", db_path=str(memory_db))
    with pytest.raises(api.EmptyMemoryError):
        api.remember(1, "kunci", "   ", db_path=str(memory_db))
    with pytest.raises(api.UnknownSensitivityError):
        api.remember(
            1, "kunci", "isi", sensitivity="rahasia", db_path=str(memory_db)
        )


def test_recall_returns_user_facts_only(memory_db):
    api.remember(1, "Warna Favorit", "Biru", db_path=str(memory_db))
    api.remember(1, "Makanan Favorit", "Nasi goreng", db_path=str(memory_db))
    api.remember(2, "Warna Rahasia", "Hitam", db_path=str(memory_db))

    result = api.recall(
        1,
        "warna favorit",
        db_path=str(memory_db),
        now=datetime(2026, 12, 3, 12, 0, 0),
    )

    assert result.mode == "on"
    assert result.candidates >= 1
    assert result.items
    assert all(item.source_table == "knowledge_memory" for item in result.items)
    titles = {item.title for item in result.items}
    assert "warna favorit" in titles
    assert "warna rahasia" not in titles
    assert result.items[0].score >= result.items[-1].score


def test_recall_budget_and_category_filter(memory_db):
    api.remember(
        1,
        "Proyek Alpha",
        "x" * 800,
        category="project",
        db_path=str(memory_db),
    )
    api.remember(
        1,
        "Preferensi Kopi",
        "y" * 800,
        category="preference",
        db_path=str(memory_db),
    )

    result = api.recall(
        1,
        "proyek alpha",
        limit=1,
        token_budget=128,
        db_path=str(memory_db),
        now=datetime(2026, 12, 3, 12, 0, 0),
    )

    assert len(result.items) <= 1
    assert result.token_estimate <= 192
    assert all(item.category == "project" for item in result.items)

    filtered = api.recall(
        1,
        "proyek alpha",
        categories=["preference"],
        db_path=str(memory_db),
        now=datetime(2026, 12, 3, 12, 0, 0),
    )
    assert filtered.items == ()


def test_soft_forget_hides_archived_until_requested(memory_db):
    hit = api.remember(1, "Warna", "Biru", db_path=str(memory_db))

    assert api.forget(1, key_topic="warna", db_path=str(memory_db)) == 1
    hidden = api.recall(1, "warna", db_path=str(memory_db))
    included = api.recall(
        1, "warna", include_archived=True, db_path=str(memory_db)
    )

    assert hidden.items == ()
    assert any(item.source_id == hit.source_id for item in included.items)
    assert api.health(1, db_path=str(memory_db))["statuses"] == {"archived": 1}


def test_hard_forget_removes_fact_sidecar_and_revisions(memory_db):
    api.remember(1, "kunci", "satu", db_path=str(memory_db))
    api.remember(1, "kunci", "dua", db_path=str(memory_db))

    assert api.forget(1, key_topic="kunci", hard=True, db_path=str(memory_db)) == 1

    assert _count(memory_db, "knowledge_memory") == 0
    assert _count(memory_db, "memory_meta") == 0
    assert _count(memory_db, "memory_revisions") == 0


def test_forget_requires_exactly_one_target(memory_db):
    with pytest.raises(api.ForgetTargetError):
        api.forget(1, db_path=str(memory_db))
    with pytest.raises(api.ForgetTargetError):
        api.forget(1, key_topic="a", source_table="knowledge_memory")
    with pytest.raises(api.ForgetTargetError):
        api.forget(1, source_table="knowledge_memory", db_path=str(memory_db))
    with pytest.raises(api.ForgetTargetError):
        api.forget(
            1,
            source_table="bukan_tabel",
            source_id=1,
            db_path=str(memory_db),
        )


def _pin(path: Path, source_id: int) -> None:
    with sqlite3.connect(path) as conn:
        conn.execute(
            "UPDATE memory_meta SET pinned = 1 WHERE source_id = ?", (source_id,)
        )


def test_pinned_fact_is_always_a_candidate(memory_db):
    pinned = api.remember(
        1, "Aturan Penting", "Selalu pakai helm", db_path=str(memory_db)
    )
    api.remember(1, "Warna Favorit", "Biru", db_path=str(memory_db))
    _pin(memory_db, pinned.source_id)

    result = api.recall(
        1,
        "warna favorit",
        db_path=str(memory_db),
        now=datetime(2026, 12, 3, 12, 0, 0),
    )

    assert pinned.source_id in {item.source_id for item in result.items}
    pinned_hit = next(
        item for item in result.items if item.source_id == pinned.source_id
    )
    assert "pinned" in pinned_hit.reasons


def test_pinned_fact_does_not_leak_across_users(memory_db):
    mine = api.remember(1, "Aturan Saya", "helm", db_path=str(memory_db))
    other = api.remember(2, "Aturan Lain", "sabuk", db_path=str(memory_db))
    _pin(memory_db, mine.source_id)
    _pin(memory_db, other.source_id)

    result = api.recall(
        1,
        "",
        db_path=str(memory_db),
        now=datetime(2026, 12, 3, 12, 0, 0),
    )

    ids = {item.source_id for item in result.items}
    assert mine.source_id in ids
    assert other.source_id not in ids


def test_health_reports_counts_without_content(memory_db):
    api.remember(1, "satu", "isi rahasia satu", db_path=str(memory_db))
    api.remember(1, "dua", "isi rahasia dua", db_path=str(memory_db))

    info = api.health(1, db_path=str(memory_db), env={"ALFA_MEMORY_V2": "on"})

    assert info["mode"] == "on"
    assert info["meta_rows"] == 2
    assert info["statuses"] == {"active": 2}
    assert info["db_size_bytes"] > 0
    assert "isi rahasia" not in repr(info)


def test_shadow_compare_logs_without_content(memory_db, caplog):
    api.remember(1, "warna favorit", "biru", db_path=str(memory_db))
    legacy = [{"key_topic": "warna favorit", "content": "biru"}]

    with caplog.at_level(logging.INFO, logger="Memory.API"):
        result = api.shadow_compare(
            1,
            "warna",
            legacy,
            db_path=str(memory_db),
            env={"ALFA_MEMORY_V2": "shadow"},
        )

    assert result["skipped"] is False
    assert result["overlap5"] == 1.0
    assert "memory_v2_shadow" in caplog.text
    assert "biru" not in caplog.text
    assert "warna" not in caplog.text


def test_shadow_skipped_when_mode_off(memory_db):
    result = api.shadow_compare(
        1,
        "apa saja",
        [],
        db_path=str(memory_db),
        env={"ALFA_MEMORY_V2": "off"},
    )
    assert result == {"skipped": True, "reason": "mode"}


def test_shadow_sampling_uses_configured_fraction():
    assert api.shadow_sampled(env={"ALFA_MEMORY_SHADOW_SAMPLE": "0"}) is False
    assert api.shadow_sampled(env={"ALFA_MEMORY_SHADOW_SAMPLE": "1"}) is True


def test_strict_mode_skips_document_candidates(memory_db, monkeypatch):
    monkeypatch.setattr(api.local_first, "mode", lambda *_: "strict")

    docs, degraded = api._document_candidates(
        1,
        "dokumen",
        limit=8,
        categories=None,
        include_archived=False,
        db_path=str(memory_db),
    )

    assert docs == []
    assert degraded is True


def test_recall_marks_degraded_when_fact_search_fails(memory_db, monkeypatch):
    def _boom(*args, **kwargs):
        raise sqlite3.OperationalError

    monkeypatch.setattr(api, "_fact_rows", _boom)

    result = api.recall(1, "apa saja", db_path=str(memory_db))

    assert result.items == ()
    assert result.degraded is True
