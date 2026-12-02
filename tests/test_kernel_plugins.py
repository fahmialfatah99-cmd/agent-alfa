"""Tes registry plugin kernel dan adapter legacy (RFC-002, A3)."""

from __future__ import annotations

import time
from typing import Any

import pytest

import plugins as legacy_plugins
from alfa.kernel import (
    ENTRY_POINT_GROUP,
    LegacyFunctionPlugin,
    PluginRegistry,
    PluginState,
)
from alfa.kernel import plugins as kernel_plugins
from alfa.plugin_api import (
    PluginHealth,
    PluginManifest,
    PluginPermissionError,
    PluginValidationError,
)


@pytest.fixture(autouse=True)
def _disable_evidence_ledger(monkeypatch):
    """A3 tidak boleh menulis ledger; event lifecycle diuji terpisah di A4."""
    monkeypatch.setenv("ALFA_EVIDENCE_LEDGER", "off")


class RecordingContext:
    plugin_name = "tests"

    def __init__(self, denied: set[str] | None = None) -> None:
        self.denied = denied or set()
        self.permissions: list[str] = []

    def get_config(self, key: str, default: str | None = None) -> str | None:
        return default

    def require_permission(self, permission: str) -> None:
        self.permissions.append(permission)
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
        detail: dict[str, Any] | None = None,
    ) -> None:
        return None

    def schedule_once(
        self,
        name: str,
        delay_seconds: int,
        payload: dict[str, Any] | None = None,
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
        health_error: Exception | None = None,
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
        self.health_error = health_error
        self.health_status = health_status
        self.health_detail = health_detail
        self.started = 0
        self.stopped = 0
        self.ctx: RecordingContext | None = None

    def start(self, ctx: RecordingContext) -> None:
        self.started += 1
        if self.start_error is not None:
            raise self.start_error
        self.ctx = ctx

    def stop(self) -> None:
        self.stopped += 1

    def health(self) -> PluginHealth:
        if self.health_error is not None:
            raise self.health_error
        return PluginHealth(status=self.health_status, detail=self.health_detail)


def legacy_fn(value: int = 1) -> int:
    """Fungsi legacy contoh."""
    return value + 1


def test_legacy_function_plugin_manifest_and_lifecycle():
    plugin = LegacyFunctionPlugin("legacy_tool", legacy_fn, "contoh")
    ctx = RecordingContext()

    assert plugin.manifest.name == "legacy_tool"
    assert plugin.manifest.capabilities == ("legacy.dynamic_tool",)
    assert plugin.manifest.permissions == ("tools.execute",)
    assert plugin.manifest.description == "contoh"
    assert plugin.execute(value=2) == 3

    plugin.start(ctx)
    plugin.start(ctx)
    assert plugin._ctx is ctx
    plugin.stop()
    plugin.stop()
    assert plugin._ctx is None
    assert plugin.health().status == "ok"


def test_registry_register_validates_and_rejects_duplicate():
    registry = PluginRegistry()
    plugin = FakePlugin()

    record = registry.register(plugin)

    assert record.state is PluginState.VALIDATED
    assert registry.get("test.plugin") is record
    assert "test.plugin" in registry
    assert len(registry) == 1

    with pytest.raises(PluginValidationError, match="already registered"):
        registry.register(FakePlugin())


def test_registry_rejects_non_plugin():
    registry = PluginRegistry()

    with pytest.raises(PluginValidationError, match="AlfaPlugin"):
        registry.register(object())  # type: ignore[arg-type]
    with pytest.raises(PluginValidationError, match="AlfaPlugin"):
        registry.register(FakePlugin)  # type: ignore[arg-type]


def test_registry_start_checks_permissions_and_health():
    registry = PluginRegistry()
    plugin = FakePlugin(permissions=("tools.execute", "net.read"))
    ctx = RecordingContext()
    registry.register(plugin)

    record = registry.start("test.plugin", ctx)
    again = registry.start("test.plugin", ctx)

    assert record is not None
    assert record.state is PluginState.RUNNING
    assert record.is_running is True
    assert record.health == PluginHealth(status="ok")
    assert ctx.permissions == ["tools.execute", "net.read"]
    assert plugin.started == 1
    assert again is record


def test_registry_start_unknown_plugin_returns_none():
    assert PluginRegistry().start("missing", RecordingContext()) is None


def test_registry_permission_failure_marks_failed():
    registry = PluginRegistry()
    plugin = FakePlugin(permissions=("tools.execute",))
    ctx = RecordingContext(denied={"tools.execute"})
    registry.register(plugin)

    record = registry.start("test.plugin", ctx)

    assert record is not None
    assert record.state is PluginState.FAILED
    assert "PluginPermissionError" in record.error
    assert plugin.started == 0


def test_registry_start_exception_is_caught_and_cleaned_up():
    registry = PluginRegistry()
    plugin = FakePlugin(start_error=RuntimeError("boom"))
    registry.register(plugin)

    record = registry.start("test.plugin", RecordingContext())

    assert record is not None
    assert record.state is PluginState.FAILED
    assert "RuntimeError: boom" in record.error
    assert plugin.stopped == 1


def test_registry_failed_health_marks_failed_and_stops():
    registry = PluginRegistry()
    plugin = FakePlugin(health_status="failed", health_detail="unhealthy")
    registry.register(plugin)

    record = registry.start("test.plugin", RecordingContext())

    assert record is not None
    assert record.state is PluginState.FAILED
    assert record.error == "unhealthy"
    assert plugin.stopped == 1


def test_registry_health_exception_is_caught():
    registry = PluginRegistry()
    plugin = FakePlugin(health_error=RuntimeError("health boom"))
    registry.register(plugin)

    record = registry.start("test.plugin", RecordingContext())

    assert record is not None
    assert record.state is PluginState.FAILED
    assert "RuntimeError: health boom" in record.error


def test_registry_health_does_not_promote_validated_plugin():
    registry = PluginRegistry()
    registry.register(FakePlugin())

    record = registry.health("test.plugin")

    assert record is not None
    assert record.state is PluginState.VALIDATED
    assert record.health == PluginHealth(status="ok")


def test_registry_health_all_checks_every_plugin():
    registry = PluginRegistry()
    registry.register(FakePlugin("plugin.a"))
    registry.register(FakePlugin("plugin.b"))

    records = registry.health_all()

    assert [record.name for record in records] == ["plugin.a", "plugin.b"]
    assert all(record.health == PluginHealth(status="ok") for record in records)


def test_registry_stop_all_uses_reverse_start_order():
    stops: list[str] = []

    class OrderedPlugin(FakePlugin):
        def stop(self) -> None:
            stops.append(self.manifest.name)
            super().stop()

    registry = PluginRegistry()
    registry.register(OrderedPlugin("plugin.a"))
    registry.register(OrderedPlugin("plugin.b"))
    registry.start_all(RecordingContext())

    stopped = registry.stop_all()

    assert stops == ["plugin.b", "plugin.a"]
    assert [record.state for record in stopped] == [
        PluginState.STOPPED,
        PluginState.STOPPED,
    ]


def test_registry_stop_error_marks_failed():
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
    assert "RuntimeError: stop boom" in record.error


def test_registry_stop_timeout_is_bounded():
    class SlowStopPlugin(FakePlugin):
        def stop(self) -> None:
            time.sleep(0.2)

    registry = PluginRegistry(stop_timeout=0.05)
    registry.register(SlowStopPlugin())
    registry.start("test.plugin", RecordingContext())

    record = registry.stop("test.plugin")

    assert record is not None
    assert record.state is PluginState.FAILED
    assert "timeout" in record.error


def test_discovery_is_disabled_by_default(monkeypatch):
    called = False

    def fake_entry_points(**kwargs):
        nonlocal called
        called = True
        return []

    monkeypatch.delenv("ALFA_KERNEL_PLUGINS", raising=False)
    monkeypatch.setattr(kernel_plugins.metadata, "entry_points", fake_entry_points)
    registry = PluginRegistry()

    assert registry.discover_entry_points() == []
    assert registry.discover_legacy_tools() == []
    assert called is False


def test_discovery_entry_points_enabled(monkeypatch):
    class FakeEntryPoint:
        name = "demo"

        def load(self):
            return FakePlugin()

    monkeypatch.setenv("ALFA_KERNEL_PLUGINS", "1")
    monkeypatch.setattr(
        kernel_plugins.metadata,
        "entry_points",
        lambda *, group: [FakeEntryPoint()] if group == ENTRY_POINT_GROUP else [],
    )
    registry = PluginRegistry()

    records = registry.discover_entry_points()

    assert len(records) == 1
    assert records[0].state is PluginState.VALIDATED
    assert registry.get("test.plugin") is records[0]


def test_discovery_failure_is_recorded(monkeypatch):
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
    registry = PluginRegistry()

    records = registry.discover_entry_points()

    assert len(records) == 1
    assert records[0].state is PluginState.FAILED
    assert "RuntimeError: load boom" in records[0].error
    assert registry.failures == (records[0],)
    assert registry.get("bad-plugin") is records[0]


def test_discovery_legacy_tools_enabled(monkeypatch):
    monkeypatch.setenv("ALFA_KERNEL_PLUGINS", "1")
    monkeypatch.setattr(legacy_plugins, "load_all_plugin_tools", lambda: [legacy_fn])
    registry = PluginRegistry()

    records = registry.discover_legacy_tools()

    assert len(records) == 1
    assert records[0].name == "legacy_fn"
    assert records[0].manifest is not None
    assert records[0].manifest.capabilities == ("legacy.dynamic_tool",)


def test_snapshot_is_safe_and_complete():
    registry = PluginRegistry()
    registry.register(FakePlugin())

    snapshot = registry.snapshot()

    assert len(snapshot) == 1
    assert snapshot[0]["name"] == "test.plugin"
    assert snapshot[0]["api_version"] == 1
    assert snapshot[0]["state"] == "validated"
    assert snapshot[0]["health"] == ""
    assert "secret" not in snapshot[0]
    assert "token" not in snapshot[0]
