"""Tes namespace kernel stabil A2 (RFC-002)."""

from __future__ import annotations

import importlib
import json
import subprocess
import sys
from pathlib import Path

import alfa.kernel as kernel
from alfa import plugin_api
from alfa.core import config, runtime_ctx
from alfa.core import perm as permissions
from alfa.core.db import durable_tasks, evidence

ROOT = Path(__file__).resolve().parents[1]


def test_kernel_reexports_plugin_contract_names():
    names = [
        "AlfaPlugin",
        "PLUGIN_API_VERSION",
        "SUPPORTED_PLUGIN_API_VERSIONS",
        "PluginContext",
        "PluginError",
        "PluginHealth",
        "PluginManifest",
        "PluginPermissionError",
        "PluginStartError",
        "PluginState",
        "PluginValidationError",
        "validate_manifest",
    ]

    for name in names:
        assert getattr(kernel, name) is getattr(plugin_api, name)


def test_kernel_reexports_stable_modules():
    assert kernel.plugin_api is plugin_api
    assert kernel.config is config
    assert kernel.runtime_ctx is runtime_ctx
    assert kernel.permissions is permissions
    assert kernel.evidence is evidence
    assert kernel.durable_tasks is durable_tasks
    assert kernel.evidence is importlib.import_module("alfa.core.db.evidence")
    assert kernel.durable_tasks is importlib.import_module(
        "alfa.core.db.durable_tasks"
    )


def test_kernel_all_names_exist():
    missing = [name for name in kernel.__all__ if not hasattr(kernel, name)]
    assert missing == []


def test_kernel_exposes_permission_policy():
    assert kernel.permissions.RiskTier is permissions.RiskTier


def test_kernel_validate_manifest_works():
    manifest = kernel.PluginManifest(
        name="hello.plugin",
        version="1.0.0",
        entrypoint="plugins.hello:hello",
    )

    assert kernel.validate_manifest(manifest) is manifest


def test_kernel_import_does_not_load_capabilities():
    code = """
import json
import sys
import alfa.kernel

forbidden = sorted(
    name
    for name in (
        "telegram",
        "requests",
        "alfa.core.cli",
        "alfa.core.brain",
        "alfa.core.database",
        "alfa.core.perm.gate",
        "alfa.core.perm.auditor",
        "alfa.tools",
        "alfa.bot",
        "alfa.dashboard",
        "alfa.swarm",
        "alfa.mcp",
        "alfa.memory",
    )
    if name in sys.modules
)
print(
    json.dumps(
        {
            "forbidden": forbidden,
            "version": alfa.kernel.PLUGIN_API_VERSION,
            "modules": len(sys.modules),
        }
    )
)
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
    assert data["version"] == kernel.PLUGIN_API_VERSION
    assert data["modules"] < 300
