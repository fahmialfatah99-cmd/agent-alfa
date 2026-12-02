"""Namespace kernel stabil ALFA (RFC-002, A2).

Paket ini adalah permukaan impor yang stabil untuk kernel 7.x. Ia hanya
me-re-export modul yang tidak bergantung pada kapabilitas (bot, tools,
dashboard, swarm, memory, mcp), sehingga ``import alfa.kernel`` tetap ringan.

Yang tersedia di alpha:

- kontrak plugin v1 dari :mod:`alfa.plugin_api`;
- konfigurasi env dari :mod:`alfa.core.config`;
- context giliran dari :mod:`alfa.core.runtime_ctx`;
- permission policy dari :mod:`alfa.core.perm`;
- evidence ledger dan durable task dari :mod:`alfa.core.db`.

Registry plugin, adapter legacy, dan event lifecycle menyusul di A3/A4.
Perubahan breaking pada namespace ini wajib melalui RFC baru.
"""

from __future__ import annotations

from alfa import plugin_api
from alfa.core import config, runtime_ctx
from alfa.core import perm as permissions
from alfa.core.db import durable_tasks, evidence
from alfa.plugin_api import (
    PLUGIN_API_VERSION,
    SUPPORTED_PLUGIN_API_VERSIONS,
    AlfaPlugin,
    HealthStatus,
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

__all__ = [
    "AlfaPlugin",
    "HealthStatus",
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
    "config",
    "durable_tasks",
    "evidence",
    "permissions",
    "plugin_api",
    "runtime_ctx",
    "validate_manifest",
]
