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


def test_check_plugins_default_reports_legacy_count(monkeypatch, tmp_path):
    monkeypatch.delenv("ALFA_KERNEL_PLUGINS", raising=False)
    for name in ("satu.py", "dua.py", "__init__.py", "runner.py", "_private.py"):
        (tmp_path / name).write_text("", encoding="utf-8")

    result = doctor.check_plugins(plugin_dir=tmp_path)

    assert result.status == "pass"
    assert "API v1" in result.detail
    assert "nonaktif" in result.detail
    assert "2 plugin legacy" in result.detail


def test_check_plugins_enabled_summarizes_state_and_health(monkeypatch, tmp_path):
    monkeypatch.setenv("ALFA_KERNEL_PLUGINS", "1")

    class FakeRegistry:
        def discover_entry_points(self):
            return []

        def snapshot(self):
            return [
                {"state": "running", "health": "ok"},
                {"state": "failed", "health": "failed"},
                {"state": "validated", "health": ""},
            ]

    result = doctor.check_plugins(registry=FakeRegistry(), plugin_dir=tmp_path)

    assert result.status == "warn"
    assert "3 plugin entry point" in result.detail
    assert "API v1" in result.detail
    assert "failed=1" in result.detail
    assert "ok=1" in result.detail
    assert "belum-dicek=1" in result.detail


def test_check_plugins_discovery_error_is_warn(monkeypatch, tmp_path):
    monkeypatch.setenv("ALFA_KERNEL_PLUGINS", "1")

    class BrokenRegistry:
        def discover_entry_points(self):
            msg = "discovery boom"
            raise RuntimeError(msg)

    result = doctor.check_plugins(registry=BrokenRegistry(), plugin_dir=tmp_path)

    assert result.status == "warn"
    assert "RuntimeError" in result.detail


def test_check_plugins_never_prints_health_detail(monkeypatch, tmp_path):
    monkeypatch.setenv("ALFA_KERNEL_PLUGINS", "1")

    class LeakyRegistry:
        def discover_entry_points(self):
            return []

        def snapshot(self):
            return [
                {
                    "state": "failed",
                    "health": "failed",
                    "health_detail": "api_key=rahasia-sekali",
                }
            ]

    result = doctor.check_plugins(registry=LeakyRegistry(), plugin_dir=tmp_path)

    assert "rahasia-sekali" not in result.detail
    assert "failed=1" in result.detail


def test_collect_checks_includes_plugin_info(monkeypatch, tmp_path):
    monkeypatch.delenv("ALFA_KERNEL_PLUGINS", raising=False)

    checks = doctor.collect_checks(root=tmp_path, env={})

    plugin_checks = [check for check in checks if check.name == "Plugin"]
    assert len(plugin_checks) == 1
    assert "API v1" in plugin_checks[0].detail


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


def test_check_local_first_default_off_is_pass():
    result = doctor.check_local_first({})

    assert result.status == "pass"
    assert "mode=off" in result.detail


def test_check_local_first_offline_mode_is_warn():
    result = doctor.check_local_first({"ALFA_OFFLINE_MODE": "true"})

    assert result.status == "warn"
    assert "embedding/graf" in result.detail


def test_check_local_first_strict_without_model_is_warn():
    result = doctor.check_local_first({"ALFA_LOCAL_FIRST": "strict"})

    assert result.status == "warn"
    assert "model default" in result.detail


def test_check_local_first_strict_with_model_is_pass():
    result = doctor.check_local_first(
        {"ALFA_LOCAL_FIRST": "strict", "ALFA_LOCAL_BRAIN_MODEL": "llama3"}
    )

    assert result.status == "pass"
    assert "llama3" in result.detail


def test_check_local_first_prefer_without_model_is_warn():
    result = doctor.check_local_first({"ALFA_LOCAL_FIRST": "prefer"})

    assert result.status == "warn"
    assert "efektif legacy" in result.detail


def test_check_local_first_invalid_mode_is_warn():
    result = doctor.check_local_first({"ALFA_LOCAL_FIRST": "kadang"})

    assert result.status == "warn"
    assert "tidak valid" in result.detail


def test_check_local_first_never_leaks_secret():
    result = doctor.check_local_first(
        {
            "ALFA_LOCAL_FIRST": "strict",
            "ALFA_LOCAL_BRAIN_MODEL": "model-lokal",
            "GEMINI_API_KEY": "rahasia-sekali",
        }
    )

    assert "rahasia-sekali" not in result.detail


def test_collect_checks_includes_local_first(monkeypatch, tmp_path):
    monkeypatch.delenv("ALFA_KERNEL_PLUGINS", raising=False)

    checks = doctor.collect_checks(root=tmp_path, env={})

    local_checks = [check for check in checks if check.name == "Local-first"]
    assert len(local_checks) == 1
    assert "mode=off" in local_checks[0].detail
