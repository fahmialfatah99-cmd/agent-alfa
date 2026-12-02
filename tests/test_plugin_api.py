"""Tes kontrak Plugin API v1 (RFC-002, A1).

Tes ini mengunci bentuk manifest, aturan validasi, health, state, dan
runtime-checkable protocol. Tidak ada loader atau runtime yang disentuh.
"""

from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from alfa.plugin_api import (
    PLUGIN_API_VERSION,
    AlfaPlugin,
    PluginContext,
    PluginError,
    PluginHealth,
    PluginManifest,
    PluginPermissionError,
    PluginStartError,
    PluginState,
    PluginValidationError,
    validate_manifest,
)

ROOT = Path(__file__).resolve().parents[1]


def _manifest(**overrides: Any) -> PluginManifest:
    values: dict[str, Any] = {
        "name": "hello.plugin",
        "version": "1.0.0",
        "entrypoint": "plugins.hello:hello",
    }
    values.update(overrides)
    return PluginManifest(**values)


def test_manifest_defaults_are_frozen_and_slotted():
    manifest = _manifest()

    assert manifest.api_version == PLUGIN_API_VERSION == 1
    assert manifest.capabilities == ()
    assert manifest.permissions == ()
    assert manifest.description == ""
    assert not hasattr(manifest, "__dict__")

    with pytest.raises(dataclasses.FrozenInstanceError):
        manifest.name = "other"  # type: ignore[misc]


def test_validate_manifest_returns_same_instance():
    manifest = _manifest(
        capabilities=("filesystem.read",),
        permissions=("tools.execute",),
        description="Plugin contoh",
    )

    assert validate_manifest(manifest) is manifest


@pytest.mark.parametrize(
    "name",
    [
        "abc",
        "a_b-c.d",
        "plugin.v1",
        "a" * 64,
    ],
)
def test_valid_manifest_names(name):
    assert validate_manifest(_manifest(name=name)).name == name


@pytest.mark.parametrize(
    "name",
    [
        "",
        "ab",
        "Abc",
        "1abc",
        "abc$",
        "abc/def",
        "a" * 65,
    ],
)
def test_invalid_manifest_names(name):
    with pytest.raises(PluginValidationError, match="name"):
        validate_manifest(_manifest(name=name))


@pytest.mark.parametrize(
    "version",
    [
        "0.0.0",
        "1.2.3",
        "10.20.30",
        "1.0.0-alpha",
        "1.0.0-rc.1",
        "1.0.0+build.5",
        "1.0.0-rc.1+build.5",
    ],
)
def test_valid_semver_versions(version):
    assert validate_manifest(_manifest(version=version)).version == version


@pytest.mark.parametrize(
    "version",
    [
        "",
        "1",
        "1.0",
        "v1.0.0",
        "01.0.0",
        "1.0.0.0",
        "1.0.0-",
        "1.0.0+",
        "1.0.0-alpha..1",
        "1.0.0-alpha_1",
    ],
)
def test_invalid_semver_versions(version):
    with pytest.raises(PluginValidationError, match="version"):
        validate_manifest(_manifest(version=version))


@pytest.mark.parametrize(
    "entrypoint",
    [
        "plugins.hello:hello",
        "pkg.sub:Class",
        "_mod:_fn",
        "mod:run",
    ],
)
def test_valid_entrypoints(entrypoint):
    assert validate_manifest(_manifest(entrypoint=entrypoint)).entrypoint == entrypoint


@pytest.mark.parametrize(
    "entrypoint",
    [
        "",
        "plugins.hello",
        ":hello",
        "plugins.hello:",
        "plugins..hello:hello",
        "plugins.hello:hello.world",
        "plugins.hello:hello world",
        "plugins-hello:hello",
    ],
)
def test_invalid_entrypoints(entrypoint):
    with pytest.raises(PluginValidationError, match="entrypoint"):
        validate_manifest(_manifest(entrypoint=entrypoint))


def test_api_version_must_match_supported_set():
    with pytest.raises(PluginValidationError, match="api_version"):
        validate_manifest(_manifest(api_version=2))

    custom = _manifest(api_version=2)
    assert validate_manifest(custom, supported_api_versions={1, 2}) is custom


@pytest.mark.parametrize("api_version", [True, "1", 1.0, None])
def test_api_version_must_be_integer(api_version):
    with pytest.raises(PluginValidationError, match="api_version"):
        validate_manifest(_manifest(api_version=api_version))


def test_capabilities_must_be_a_tuple_of_non_empty_unique_strings():
    with pytest.raises(PluginValidationError, match="capabilities"):
        validate_manifest(_manifest(capabilities=["filesystem.read"]))
    with pytest.raises(PluginValidationError, match="capabilities"):
        validate_manifest(_manifest(capabilities=("",)))
    with pytest.raises(PluginValidationError, match="capabilities"):
        validate_manifest(_manifest(capabilities=("  ",)))
    with pytest.raises(PluginValidationError, match="duplicate"):
        validate_manifest(_manifest(capabilities=("a", "a")))
    with pytest.raises(PluginValidationError, match="capabilities"):
        validate_manifest(_manifest(capabilities=(1,)))


def test_permissions_must_be_a_tuple_of_non_empty_unique_strings():
    with pytest.raises(PluginValidationError, match="permissions"):
        validate_manifest(_manifest(permissions=["tools.execute"]))
    with pytest.raises(PluginValidationError, match="permissions"):
        validate_manifest(_manifest(permissions=("",)))
    with pytest.raises(PluginValidationError, match="duplicate"):
        validate_manifest(_manifest(permissions=("tools.execute", "tools.execute")))


def test_manifest_name_must_be_unique_in_registry():
    with pytest.raises(PluginValidationError, match="already registered"):
        validate_manifest(_manifest(), existing_names={"hello.plugin"})


def test_manifest_description_must_be_string():
    with pytest.raises(PluginValidationError, match="description"):
        validate_manifest(_manifest(description=123))


def test_validate_manifest_rejects_non_manifest():
    with pytest.raises(PluginValidationError, match="PluginManifest"):
        validate_manifest("not-a-manifest")  # type: ignore[arg-type]


def test_validation_error_is_plugin_error():
    with pytest.raises(PluginError) as exc_info:
        validate_manifest(_manifest(name="X"))

    assert isinstance(exc_info.value, PluginValidationError)


def test_health_defaults_and_explicit_status():
    assert PluginHealth(status="ok") == PluginHealth(status="ok", detail="")
    health = PluginHealth(status="degraded", detail="queue penuh")
    assert health.status == "degraded"
    assert health.detail == "queue penuh"


def test_plugin_state_values_are_stable():
    assert [state.value for state in PluginState] == [
        "discovered",
        "validated",
        "running",
        "stopped",
        "failed",
    ]
    assert PluginState("running") is PluginState.RUNNING
    assert str(PluginState.RUNNING) == "running"


class _FakeContext:
    plugin_name = "hello.plugin"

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
        return None


class _FakePlugin:
    manifest = _manifest()

    def start(self, ctx: PluginContext) -> None:
        return None

    def stop(self) -> None:
        return None

    def health(self) -> PluginHealth:
        return PluginHealth(status="ok")


class _IncompletePlugin:
    manifest = _manifest()

    def start(self, ctx: PluginContext) -> None:
        return None


def test_context_protocol_is_runtime_checkable():
    assert isinstance(_FakeContext(), PluginContext)


def test_plugin_protocol_is_runtime_checkable():
    assert isinstance(_FakePlugin(), AlfaPlugin)
    assert not isinstance(_IncompletePlugin(), AlfaPlugin)


def test_permission_and_start_errors_are_plugin_errors():
    assert issubclass(PluginPermissionError, PluginError)
    assert issubclass(PluginStartError, PluginError)


def test_plugin_api_import_does_not_load_runtime_packages():
    code = """
import json
import sys
import alfa.plugin_api

forbidden = sorted(
    name
    for name in (
        "telegram",
        "requests",
        "alfa.core",
        "alfa.tools",
        "alfa.bot",
        "alfa.dashboard",
        "alfa.swarm",
        "alfa.mcp",
        "alfa.memory",
        "plugins",
    )
    if name in sys.modules
)
print(json.dumps({"forbidden": forbidden, "version": alfa.plugin_api.PLUGIN_API_VERSION}))
"""
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout.strip().splitlines()[-1])
    assert data["forbidden"] == []
    assert data["version"] == PLUGIN_API_VERSION
