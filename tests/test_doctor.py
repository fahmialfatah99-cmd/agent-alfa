"""Tes untuk ``alfa doctor`` (pemeriksaan kesehatan instalasi)."""

from __future__ import annotations

import json
import sqlite3
import sys

import pytest

from alfa.core.cli import app, doctor


def test_check_python_accepts_supported_version():
    assert doctor.check_python((3, 12, 0)).status == "pass"
    assert doctor.check_python((3, 14, 4)).status == "pass"


def test_check_python_rejects_old_version():
    result = doctor.check_python((3, 11, 9))
    assert result.status == "fail"
    assert "3.11.9" in result.detail


def test_check_database_missing_is_warn(tmp_path):
    result = doctor.check_database(tmp_path / "belum-ada.db")
    assert result.status == "warn"
    assert "belum ada" in result.detail


def test_check_database_counts_tables(tmp_path):
    path = tmp_path / "agent_data.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE satu (id INTEGER)")
        conn.execute("CREATE TABLE dua (id INTEGER)")

    result = doctor.check_database(path)
    assert result.status == "pass"
    assert "2 tabel" in result.detail


def test_check_secrets_requires_private_mode(tmp_path):
    path = tmp_path / "secrets.env"
    path.write_text("# komentar\nA=1\nB=2\n", encoding="utf-8")
    path.chmod(0o600)
    assert doctor.check_secrets(path).status == "pass"

    path.chmod(0o644)
    assert doctor.check_secrets(path).status == "warn"


def test_check_env_never_leaks_secret_values():
    result = doctor.check_env(
        {
            "TELEGRAM_BOT_TOKEN": "token-rahasia",
            "GEMINI_API_KEY": "kunci-rahasia",
            "DASHBOARD_AUTH_TOKEN": "",
        }
    )
    assert result.status == "warn"
    assert "token-rahasia" not in result.detail
    assert "kunci-rahasia" not in result.detail


def test_check_env_counts_keys_from_secret_file():
    result = doctor.check_env({}, {"TELEGRAM_BOT_TOKEN"})
    assert result.status == "warn"
    assert "TELEGRAM_BOT_TOKEN" in result.detail
    assert "GEMINI_API_KEY" in result.detail


def test_check_env_all_present_is_pass():
    result = doctor.check_env(
        {
            "TELEGRAM_BOT_TOKEN": "a",
            "GEMINI_API_KEY": "b",
            "DASHBOARD_AUTH_TOKEN": "c",
        }
    )
    assert result.status == "pass"


def test_check_config_packs_available():
    result = doctor.check_config_packs()
    assert result.status == "pass"
    assert "default.json" in result.detail


def test_check_optional_modules_returns_status():
    result = doctor.check_optional_modules()
    assert result.status in {"pass", "warn"}


def test_run_doctor_json_reports_summary(monkeypatch, capsys):
    checks = [
        doctor.Check("Python", "pass", "3.14.4"),
        doctor.Check("Database", "warn", "belum ada"),
        doctor.Check("Secret", "fail", "mode 644"),
    ]
    monkeypatch.setattr(doctor, "collect_checks", lambda **_: checks)

    code = doctor.run_doctor(json_output=True)
    payload = json.loads(capsys.readouterr().out)

    assert code == 1
    assert payload["summary"] == {"pass": 1, "warn": 1, "fail": 1}
    assert payload["checks"][2]["status"] == "fail"


def test_cli_wires_doctor_subcommand(monkeypatch):
    received = {}

    def fake_run_doctor(json_output: bool = False) -> int:
        received["json"] = json_output
        return 0

    monkeypatch.setattr(doctor, "run_doctor", fake_run_doctor)
    monkeypatch.setattr(sys, "argv", ["alfa", "doctor", "--json"])

    with pytest.raises(SystemExit) as exc:
        app.main()

    assert exc.value.code == 0
    assert received == {"json": True}


def test_run_doctor_exit_zero_when_no_fail(monkeypatch, capsys):
    monkeypatch.setattr(
        doctor,
        "collect_checks",
        lambda **_: [doctor.Check("Python", "pass", "3.14.4")],
    )

    assert doctor.run_doctor() == 0
    assert "1 pass, 0 warn, 0 fail" in capsys.readouterr().out
