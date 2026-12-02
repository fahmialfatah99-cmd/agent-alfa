"""Tes event lifecycle plugin di evidence ledger (RFC-002, A4).

Semua tes memakai DB sementara. Tidak ada koneksi ke database produksi,
bot, dashboard, atau sesi WhatsApp.
"""

from __future__ import annotations

import json
import sqlite3

import pytest

import alfa.kernel.plugins as kernel_plugins
from alfa.core.db import evidence
from alfa.core.db.connection import get_sync_db, init_db_sync
from alfa.kernel import (
    PluginRegistry,
    PluginState,
)
from alfa.plugin_api import (
    PluginHealth,
    PluginManifest,
    PluginPermissionError,
)


@pytest.fixture()
def isolated_ledger(tmp_path, monkeypatch):
    db_file = str(tmp_path / "plugin_evidence.db")
    monkeypatch.setenv("ALFA_DB_PATH", db_file)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("ALFA_EVIDENCE_LEDGER", "on")
    init_db_sync()
    with get_sync_db() as conn:
        try:
            conn.execute("DELETE FROM evidence_ledger")
            conn.commit()
        except sqlite3.Error:
            pass
    return db_file


class RecordingContext:
    plugin_name = "tests"

    def __init__(self, denied: set[str] | None = None) -> None:
        self.denied = denied or set()

    def get_config(self, key: str, default: str | None = None) -> str | None:
        return default

    def require_permission(self, permission: str) -> None:
        if permission in self.denied:
            msg = f"permission denied: {permission}"
            raise PluginPermissionError(msg)

    def record_evidence(
        self,
        action: str,
        *,
        status: str = "success",
        path: str = "",
        sha256: str = "",
        detail: dict | None = None,
    ) -> None:
        return None

    def schedule_once(
        self,
        name: str,
        delay_seconds: int,
        payload: dict | None = None,
    ) -> str:
        return "task-1"

    def log(self, level: str, message: str) -> None:
        return None


class FakePlugin:
    def __init__(
        self,
        name: str = "test.plugin",
        *,
        permissions: tuple[str, ...] = (),
        start_error: Exception | None = None,
        health_status: str = "ok",
        health_detail: str = "",
    ) -> None:
        self.manifest = PluginManifest(
            name=name,
            version="1.0.0",
            entrypoint=f"tests.fake:{name.replace('.', '_')}",
            permissions=permissions,
        )
        self.start_error = start_error
        self.health_status = health_status
        self.health_detail = health_detail

    def start(self, ctx: RecordingContext) -> None:
        if self.start_error is not None:
            raise self.start_error

    def stop(self) -> None:
        return None

    def health(self) -> PluginHealth:
        return PluginHealth(status=self.health_status, detail=self.health_detail)


def _rows(limit: int = 20) -> list[dict]:
    return evidence.list_evidence_sync(limit=limit)


def _detail(row: dict) -> dict:
    return json.loads(row["meta"]["detail"])


def test_record_plugin_event_writes_redacted_row(isolated_ledger):
    row = evidence.record_plugin_event(
        "plugin_start",
        plugin="hello.plugin",
        detail={"version": "1.0.0", "api_key": "supersecret"},
    )

    assert row is not None
    rows = _rows()
    assert len(rows) == 1
    stored = rows[0]
    assert stored["tool"] == "plugin:hello.plugin"
    assert stored["action"] == "plugin_start"
    assert stored["status"] == "success"
    assert "supersecret" not in stored["excerpt"]
    assert "***" in stored["excerpt"]
    assert stored["meta"]["plugin"] == "hello.plugin"
    assert stored["meta"]["event"] == "plugin_start"
    assert "supersecret" not in stored["meta"]["detail"]
    assert stored["created_at"]


def test_record_plugin_event_off_mode_writes_nothing(isolated_ledger, monkeypatch):
    monkeypatch.setenv("ALFA_EVIDENCE_LEDGER", "off")

    assert (
        evidence.record_plugin_event("plugin_start", plugin="hello.plugin") is None
    )
    assert _rows() == []


@pytest.mark.parametrize(
    "event",
    ["", "plugin_health", "plugin_crash", "tool_exec", None, 1, ["plugin_start"]],
)
def test_record_plugin_event_rejects_unknown_event(isolated_ledger, event):
    assert evidence.record_plugin_event(event, plugin="hello.plugin") is None  # type: ignore[arg-type]
    assert _rows() == []


@pytest.mark.parametrize("plugin", ["", "   ", None])
def test_record_plugin_event_requires_plugin_name(isolated_ledger, plugin):
    assert evidence.record_plugin_event("plugin_start", plugin=plugin) is None  # type: ignore[arg-type]
    assert _rows() == []


def test_record_plugin_event_normalizes_status(isolated_ledger):
    evidence.record_plugin_event(
        "plugin_failed", plugin="a.plugin", status="ERROR", detail="boom"
    )
    evidence.record_plugin_event(
        "plugin_start", plugin="b.plugin", status="tidak-dikenal"
    )

    rows = _rows()
    assert [(row["tool"], row["status"]) for row in rows] == [
        ("plugin:b.plugin", "success"),
        ("plugin:a.plugin", "error"),
    ]


def test_record_plugin_event_is_fail_soft_on_db_error(isolated_ledger, monkeypatch):
    def broken_db():
        msg = "db mati"
        raise sqlite3.OperationalError(msg)

    monkeypatch.setattr(evidence, "get_sync_db", broken_db)

    assert evidence.record_plugin_event("plugin_start", plugin="hello.plugin") is None


def test_registry_start_records_plugin_start(isolated_ledger):
    registry = PluginRegistry()
    registry.register(FakePlugin())

    record = registry.start("test.plugin", RecordingContext())

    assert record is not None
    assert record.state is PluginState.RUNNING
    rows = _rows()
    assert len(rows) == 1
    assert rows[0]["action"] == "plugin_start"
    assert rows[0]["status"] == "success"
    assert _detail(rows[0])["state"] == "running"
    assert _detail(rows[0])["version"] == "1.0.0"


def test_registry_start_failure_records_plugin_failed(isolated_ledger):
    registry = PluginRegistry()
    registry.register(FakePlugin(start_error=RuntimeError("boom")))

    record = registry.start("test.plugin", RecordingContext())

    assert record is not None
    assert record.state is PluginState.FAILED
    rows = _rows()
    assert len(rows) == 1
    assert rows[0]["action"] == "plugin_failed"
    assert rows[0]["status"] == "error"
    assert "RuntimeError: boom" in _detail(rows[0])["error"]


def test_registry_permission_failure_records_plugin_failed(isolated_ledger):
    registry = PluginRegistry()
    registry.register(FakePlugin(permissions=("tools.execute",)))

    registry.start("test.plugin", RecordingContext(denied={"tools.execute"}))

    rows = _rows()
    assert len(rows) == 1
    assert rows[0]["action"] == "plugin_failed"
    assert "PluginPermissionError" in _detail(rows[0])["error"]


def test_registry_failed_health_records_plugin_failed(isolated_ledger):
    registry = PluginRegistry()
    registry.register(
        FakePlugin(health_status="failed", health_detail="tidak sehat")
    )

    registry.start("test.plugin", RecordingContext())

    rows = _rows()
    assert len(rows) == 1
    assert rows[0]["action"] == "plugin_failed"
    assert _detail(rows[0])["health"] == "failed"
    assert _detail(rows[0])["error"] == "tidak sehat"


def test_registry_stop_records_plugin_stop(isolated_ledger):
    registry = PluginRegistry()
    registry.register(FakePlugin())
    registry.start("test.plugin", RecordingContext())

    record = registry.stop("test.plugin")

    assert record is not None
    assert record.state is PluginState.STOPPED
    rows = _rows()
    assert [row["action"] for row in rows] == ["plugin_stop", "plugin_start"]
    assert rows[0]["status"] == "success"


def test_registry_stop_failure_records_plugin_failed(isolated_ledger):
    class BadStopPlugin(FakePlugin):
        def stop(self) -> None:
            msg = "stop boom"
            raise RuntimeError(msg)

    registry = PluginRegistry()
    registry.register(BadStopPlugin())
    registry.start("test.plugin", RecordingContext())

    record = registry.stop("test.plugin")

    assert record is not None
    assert record.state is PluginState.FAILED
    rows = _rows()
    assert rows[0]["action"] == "plugin_failed"
    assert _detail(rows[0])["phase"] == "stop"
    assert "RuntimeError: stop boom" in _detail(rows[0])["error"]


def test_registry_successful_health_check_does_not_write(isolated_ledger):
    registry = PluginRegistry()
    registry.register(FakePlugin())
    registry.start("test.plugin", RecordingContext())
    assert len(_rows()) == 1

    record = registry.health("test.plugin")

    assert record is not None
    assert record.state is PluginState.RUNNING
    assert len(_rows()) == 1


def test_registry_health_failure_is_recorded_once(isolated_ledger):
    plugin = FakePlugin()
    registry = PluginRegistry()
    registry.register(plugin)
    registry.start("test.plugin", RecordingContext())
    plugin.health_status = "failed"

    registry.health("test.plugin")
    registry.health("test.plugin")

    rows = _rows()
    assert [row["action"] for row in rows] == ["plugin_failed", "plugin_start"]


def test_registry_discovery_failure_records_plugin_failed(
    isolated_ledger, monkeypatch
):
    class BadEntryPoint:
        name = "bad-plugin"

        def load(self):
            msg = "load boom"
            raise RuntimeError(msg)

    monkeypatch.setenv("ALFA_KERNEL_PLUGINS", "1")
    monkeypatch.setattr(
        kernel_plugins.metadata,
        "entry_points",
        lambda *, group: [BadEntryPoint()],
    )

    records = PluginRegistry().discover_entry_points()

    assert len(records) == 1
    rows = _rows()
    assert len(rows) == 1
    assert rows[0]["tool"] == "plugin:bad-plugin"
    assert rows[0]["action"] == "plugin_failed"
    assert _detail(rows[0])["phase"] == "discovery"


def test_registry_event_failure_does_not_break_lifecycle(
    isolated_ledger, monkeypatch
):
    def broken_event(*args, **kwargs):
        msg = "ledger rusak"
        raise RuntimeError(msg)

    monkeypatch.setattr(kernel_plugins, "record_plugin_event", broken_event)
    registry = PluginRegistry()
    registry.register(FakePlugin())

    record = registry.start("test.plugin", RecordingContext())

    assert record is not None
    assert record.state is PluginState.RUNNING
    assert _rows() == []
