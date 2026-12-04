"""Tes subcommand ``alfa memory`` (status/backfill)."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from alfa.core.cli import app
from alfa.core.cli.memory import run_memory


def _invoke(monkeypatch, db_path: Path, *args: str) -> int:
    monkeypatch.setenv("ALFA_DB_PATH", str(db_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("ALFA_MEMORY_V2", raising=False)
    monkeypatch.setattr(sys, "argv", ["alfa", "memory", *args])
    with pytest.raises(SystemExit) as exc:
        app.main()
    return int(exc.value.code)


def _tables(path: Path) -> set[str]:
    with sqlite3.connect(path) as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    return {str(row[0]) for row in rows}


def _seed_fact(path: Path) -> None:
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE knowledge_memory (id INTEGER PRIMARY KEY, user_id INTEGER)"
        )
        conn.execute("INSERT INTO knowledge_memory (id, user_id) VALUES (1, 10)")


def _seed_recall_fact(path: Path) -> None:
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE knowledge_memory ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, "
            "category TEXT DEFAULT 'general', key_topic TEXT NOT NULL, "
            "content TEXT NOT NULL, "
            "updated_at DATETIME DEFAULT CURRENT_TIMESTAMP)"
        )
        conn.execute(
            "INSERT INTO knowledge_memory "
            "(user_id, category, key_topic, content, updated_at) "
            "VALUES (10, 'preference', 'warna favorit', "
            "'Biru adalah warna favorit saya', '2026-12-01 10:00:00')"
        )


def _seed_revisions(path: Path) -> None:
    from alfa.memory.schema import ensure_memory_schema

    ensure_memory_schema(str(path))
    now = datetime.now()
    with sqlite3.connect(path) as conn:
        for source_id, content, age in (
            (1, "versi lama", timedelta(days=800)),
            (1, "versi tengah", timedelta(days=1)),
            (1, "versi baru", timedelta()),
        ):
            replaced_at = (now - age).strftime("%Y-%m-%d %H:%M:%S")
            conn.execute(
                "INSERT INTO memory_revisions "
                "(user_id, source_table, source_id, key_topic, category, "
                "content, content_hash, replaced_at) "
                "VALUES (10, 'knowledge_memory', ?, 'warna favorit', "
                "'preference', ?, ?, ?)",
                (source_id, content, content, replaced_at),
            )


def test_status_json_on_empty_db(monkeypatch, tmp_path, capsys):
    path = tmp_path / "kosong.db"
    sqlite3.connect(path).close()

    code = _invoke(monkeypatch, path, "status", "--json")
    payload = json.loads(capsys.readouterr().out)

    assert code == 0
    assert payload["schema"] is False
    assert payload["memory_v2"] == "off"
    assert payload["source_tables"]["knowledge_memory"] == 0


def test_backfill_dry_run_json_does_not_write(monkeypatch, tmp_path, capsys):
    path = tmp_path / "memory.db"
    _seed_fact(path)

    code = _invoke(monkeypatch, path, "backfill", "--dry-run", "--json")
    payload = json.loads(capsys.readouterr().out)

    assert code == 0
    assert payload["dry_run"] is True
    assert payload["inserted"] == 1
    assert "memory_meta" not in _tables(path)


def test_backfill_writes_and_is_idempotent(monkeypatch, tmp_path, capsys):
    path = tmp_path / "memory.db"
    _seed_fact(path)

    _invoke(monkeypatch, path, "backfill", "--json")
    first = json.loads(capsys.readouterr().out)
    _invoke(monkeypatch, path, "backfill", "--json")
    second = json.loads(capsys.readouterr().out)

    assert first["inserted"] == 1
    assert second["inserted"] == 0
    assert first["integrity"] == "ok"
    assert "memory_meta" in _tables(path)


def test_status_human_output(monkeypatch, tmp_path, capsys):
    path = tmp_path / "kosong.db"
    sqlite3.connect(path).close()

    code = _invoke(monkeypatch, path, "status")

    assert code == 0
    assert "ALFA Memory v2" in capsys.readouterr().out


def test_memory_without_subcommand_exits_two(monkeypatch, tmp_path):
    path = tmp_path / "kosong.db"

    code = _invoke(monkeypatch, path)

    assert code == 2


def test_run_memory_unknown_command_returns_two(capsys):
    args = argparse.Namespace(memory_command="hapus", json=False)

    assert run_memory(args) == 2
    assert "status|backfill|recall|prune" in capsys.readouterr().out


def test_recall_json_reads_fact_without_writing_sidecar(
    monkeypatch, tmp_path, capsys
):
    path = tmp_path / "recall.db"
    _seed_recall_fact(path)
    from alfa.memory import vector

    monkeypatch.setattr(vector, "semantic_search", lambda **_: [])

    code = _invoke(monkeypatch, path, "recall", "10", "warna favorit", "--json")
    payload = json.loads(capsys.readouterr().out)

    assert code == 0
    assert payload["user_id"] == 10
    assert payload["query"] == "warna favorit"
    assert payload["mode"] == "off"
    assert payload["items"][0]["title"] == "warna favorit"
    assert "memory_meta" not in _tables(path)


def test_recall_human_output(monkeypatch, tmp_path, capsys):
    path = tmp_path / "recall.db"
    _seed_recall_fact(path)
    from alfa.memory import vector

    monkeypatch.setattr(vector, "semantic_search", lambda **_: [])

    code = _invoke(monkeypatch, path, "recall", "10", "warna favorit")

    out = capsys.readouterr().out
    assert code == 0
    assert "Recall Memory v2" in out
    assert "warna favorit" in out


def test_prune_dry_run_does_not_delete(monkeypatch, tmp_path, capsys):
    path = tmp_path / "prune.db"
    _seed_revisions(path)

    code = _invoke(monkeypatch, path, "prune", "--dry-run", "--json")
    payload = json.loads(capsys.readouterr().out)

    assert code == 0
    assert payload["dry_run"] is True
    assert payload["revisions_before"] == 3
    assert payload["deleted"] == 1
    assert payload["expired"] + payload["overflow"] == payload["deleted"]
    assert payload["revisions_after"] == 2
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM memory_revisions").fetchone()[0] == 3


def test_prune_keeps_latest_and_removes_expired(monkeypatch, tmp_path, capsys):
    path = tmp_path / "prune.db"
    _seed_revisions(path)

    code = _invoke(
        monkeypatch, path, "prune", "--keep", "1", "--days", "365", "--json"
    )
    payload = json.loads(capsys.readouterr().out)

    assert code == 0
    assert payload["deleted"] == 2
    assert payload["expired"] + payload["overflow"] == payload["deleted"]
    assert payload["revisions_after"] == 1
    with sqlite3.connect(path) as conn:
        rows = conn.execute("SELECT content FROM memory_revisions").fetchall()
    assert rows == [("versi baru",)]


def test_prune_missing_schema_does_not_create_tables(monkeypatch, tmp_path, capsys):
    path = tmp_path / "kosong.db"
    sqlite3.connect(path).close()

    code = _invoke(monkeypatch, path, "prune", "--json")
    payload = json.loads(capsys.readouterr().out)

    assert code == 0
    assert payload["schema"] is False
    assert payload["deleted"] == 0
    assert "memory_revisions" not in _tables(path)


def test_prune_human_output(monkeypatch, tmp_path, capsys):
    path = tmp_path / "prune.db"
    _seed_revisions(path)

    code = _invoke(monkeypatch, path, "prune", "--dry-run")

    out = capsys.readouterr().out
    assert code == 0
    assert "Prune Memory v2" in out
    assert "keep=20/key" in out
