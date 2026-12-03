"""Tes subcommand ``alfa memory`` (status/backfill)."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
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
    args = argparse.Namespace(memory_command="recall", json=False)

    assert run_memory(args) == 2
    assert "status|backfill" in capsys.readouterr().out
