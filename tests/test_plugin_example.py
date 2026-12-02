"""Tes contoh plugin A6: manifest, lifecycle, dan registry (RFC-002)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest

from alfa.kernel import PluginRegistry, PluginState
from alfa.plugin_api import AlfaPlugin, PluginHealth, validate_manifest

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "plugins" / "hello" / "alfa_hello.py"


@pytest.fixture(autouse=True)
def _disable_evidence_ledger(monkeypatch):
    monkeypatch.setenv("ALFA_EVIDENCE_LEDGER", "off")


def _load_example():
    spec = importlib.util.spec_from_file_location("alfa_hello_example", EXAMPLE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeContext:
    plugin_name = "hello.plugin"

    def __init__(self) -> None:
        self.logs: list[tuple[str, str]] = []

    def get_config(self, key: str, default: str | None = None) -> str | None:
        return default

    def require_permission(self, permission: str) -> None:
        return None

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
        self.logs.append((level, message))


def test_example_manifest_is_valid_and_plugin_protocol():
    module = _load_example()
    plugin = module.HelloPlugin()

    assert validate_manifest(plugin.manifest) is plugin.manifest
    assert plugin.manifest.name == "hello.plugin"
    assert plugin.manifest.api_version == 1
    assert plugin.manifest.permissions == ()
    assert isinstance(plugin, AlfaPlugin)


def test_example_start_stop_health_are_idempotent():
    module = _load_example()
    plugin = module.HelloPlugin()
    ctx = FakeContext()

    assert plugin.health() == PluginHealth(status="degraded", detail="belum dimulai")

    plugin.start(ctx)
    plugin.start(ctx)
    assert plugin.health() == PluginHealth(status="ok", detail="siap")
    assert ctx.logs == [("info", "hello.plugin started")]

    plugin.stop()
    plugin.stop()
    assert plugin.health() == PluginHealth(status="degraded", detail="belum dimulai")


def test_example_runs_through_kernel_registry():
    module = _load_example()
    registry = PluginRegistry()
    registry.register(module.HelloPlugin())

    record = registry.start("hello.plugin", FakeContext())

    assert record is not None
    assert record.state is PluginState.RUNNING
    assert record.health == PluginHealth(status="ok", detail="siap")

    stopped = registry.stop("hello.plugin")
    assert stopped is not None
    assert stopped.state is PluginState.STOPPED
