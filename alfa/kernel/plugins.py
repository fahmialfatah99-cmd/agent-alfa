"""Registry plugin kernel dan adapter legacy (RFC-002, A3).

Registry ini hanya aktif saat ``ALFA_KERNEL_PLUGINS=1``. Saat flag mati,
loader lama di ``plugins/`` tetap menjadi satu-satunya jalur dan modul ini
tidak menyentuh database, bot, atau sesi WhatsApp.

Lifecycle yang dijaga:

``discover -> validate -> permission check -> start -> health``

Kegagalan plugin dicatat sebagai state ``failed`` dan tidak boleh keluar
dari kernel. ``stop()`` dipanggil berurutan terbalik saat shutdown dengan
batas waktu.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from importlib import metadata
from typing import Any

from alfa.core.config import env_bool
from alfa.core.db.evidence import record_plugin_event
from alfa.plugin_api import (
    AlfaPlugin,
    PluginContext,
    PluginHealth,
    PluginManifest,
    PluginState,
    PluginValidationError,
    validate_manifest,
)

logger = logging.getLogger("Kernel.Plugins")

#: Grup entry point resmi untuk plugin kernel.
ENTRY_POINT_GROUP = "alfa.plugins"

#: Flag yang mengaktifkan discovery/registry baru.
FEATURE_FLAG = "ALFA_KERNEL_PLUGINS"

#: Batas waktu default untuk satu pemanggilan ``stop()``.
DEFAULT_STOP_TIMEOUT_SECONDS = 5.0


def kernel_plugins_enabled() -> bool:
    """True bila registry plugin kernel diaktifkan lewat env."""
    return env_bool(FEATURE_FLAG, False)


@dataclass(slots=True)
class PluginRecord:
    """Satu entri registry, termasuk plugin yang gagal dimuat."""

    name: str
    state: PluginState
    plugin: AlfaPlugin | None = None
    manifest: PluginManifest | None = None
    health: PluginHealth | None = None
    error: str = ""

    @property
    def is_running(self) -> bool:
        """True bila plugin sedang berjalan."""
        return self.state is PluginState.RUNNING


class LegacyFunctionPlugin:
    """Membungkus satu fungsi dynamic plugin lama sebagai ``AlfaPlugin``.

    Manifest sintetis memakai permission ``tools.execute`` dan capability
    ``legacy.dynamic_tool``. Fungsi asli tetap dieksekusi lewat loader lama;
    adapter ini hanya menyediakan lifecycle dan metadata.
    """

    def __init__(
        self,
        name: str,
        fn: Callable[..., Any],
        description: str = "",
        *,
        version: str = "0.0.0",
    ) -> None:
        if not callable(fn):
            msg = "legacy plugin function must be callable"
            raise PluginValidationError(msg)
        function_name = getattr(fn, "__name__", name)
        doc = (description or getattr(fn, "__doc__", "") or "").strip()
        self.manifest = PluginManifest(
            name=name,
            version=version,
            entrypoint=f"plugins.{name}:{function_name}",
            capabilities=("legacy.dynamic_tool",),
            permissions=("tools.execute",),
            description=doc[:200],
        )
        self._fn = fn
        self._ctx: PluginContext | None = None

    def start(self, ctx: PluginContext) -> None:
        """Simpan context; idempoten bila dipanggil ganda."""
        self._ctx = ctx

    def stop(self) -> None:
        """Lepaskan context; aman bila plugin belum pernah start."""
        self._ctx = None

    def health(self) -> PluginHealth:
        """Legacy function tidak punya health check khusus."""
        return PluginHealth(status="ok")

    def execute(self, **kwargs: Any) -> Any:
        """Jalankan fungsi legacy dengan argumen keyword."""
        return self._fn(**kwargs)


class PluginRegistry:
    """Registry in-memory untuk plugin kernel.

    Registry tidak melakukan I/O saat dibuat. Discovery dan start harus
    dipanggil eksplisit oleh kernel/doctor.
    """

    def __init__(self, *, stop_timeout: float = DEFAULT_STOP_TIMEOUT_SECONDS) -> None:
        self._records: dict[str, PluginRecord] = {}
        self._failed: list[PluginRecord] = []
        self._start_order: list[str] = []
        self._stop_timeout = max(0.1, float(stop_timeout))

    def __len__(self) -> int:
        return len(self._records) + len(self._failed)

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and (
            name in self._records or any(r.name == name for r in self._failed)
        )

    @property
    def records(self) -> tuple[PluginRecord, ...]:
        """Semua record yang berhasil didaftarkan."""
        return tuple(self._records.values())

    @property
    def failures(self) -> tuple[PluginRecord, ...]:
        """Record plugin yang gagal saat discovery/validasi."""
        return tuple(self._failed)

    def get(self, name: str) -> PluginRecord | None:
        """Cari record berdasarkan nama manifest atau nama entry point."""
        record = self._records.get(name)
        if record is not None:
            return record
        for failed in self._failed:
            if failed.name == name:
                return failed
        return None

    def register(self, plugin: AlfaPlugin) -> PluginRecord:
        """Validasi dan daftarkan satu plugin.

        Raises:
            PluginValidationError: Bila plugin tidak memenuhi protocol atau
                manifest-nya tidak valid/duplikat.
        """
        if isinstance(plugin, type) or not isinstance(plugin, AlfaPlugin):
            msg = "plugin does not implement AlfaPlugin"
            raise PluginValidationError(msg)
        manifest = validate_manifest(
            plugin.manifest,
            existing_names=set(self._records),
        )
        record = PluginRecord(
            name=manifest.name,
            state=PluginState.VALIDATED,
            plugin=plugin,
            manifest=manifest,
        )
        self._records[manifest.name] = record
        return record

    def discover_entry_points(self) -> list[PluginRecord]:
        """Muat plugin dari entry point ``alfa.plugins`` bila flag aktif."""
        if not kernel_plugins_enabled():
            return []
        try:
            entry_points = metadata.entry_points(group=ENTRY_POINT_GROUP)
        except Exception as exc:  # noqa: BLE001 — discovery tidak boleh menjatuhkan kernel
            return [self._record_discovery_failure(ENTRY_POINT_GROUP, exc)]

        discovered: list[PluginRecord] = []
        for entry_point in entry_points:
            name = getattr(entry_point, "name", "") or "unknown"
            try:
                loaded = entry_point.load()
                if isinstance(loaded, type):
                    loaded = loaded()
                discovered.append(self.register(loaded))
            except Exception as exc:  # noqa: BLE001 — plugin pihak ketiga
                discovered.append(self._record_discovery_failure(name, exc))
        return discovered

    def discover_legacy_tools(self) -> list[PluginRecord]:
        """Bungkus fungsi ``plugins/*.py`` yang sudah dimuat sebagai plugin."""
        if not kernel_plugins_enabled():
            return []
        try:
            from plugins import load_all_plugin_tools

            tools = load_all_plugin_tools()
        except Exception as exc:  # noqa: BLE001 — loader lama tidak boleh menjatuhkan kernel
            return [self._record_discovery_failure("legacy", exc)]

        discovered: list[PluginRecord] = []
        for fn in tools:
            name = getattr(fn, "__name__", "") or "legacy_plugin"
            try:
                discovered.append(self.register(LegacyFunctionPlugin(name, fn)))
            except Exception as exc:  # noqa: BLE001 — plugin legacy pihak ketiga
                discovered.append(self._record_discovery_failure(name, exc))
        return discovered

    def discover(self, *, legacy: bool = True) -> list[PluginRecord]:
        """Jalankan discovery entry point dan, opsional, adapter legacy."""
        discovered = self.discover_entry_points()
        if legacy:
            discovered.extend(self.discover_legacy_tools())
        return discovered

    def start(self, name: str, ctx: PluginContext) -> PluginRecord | None:
        """Jalankan satu plugin dengan permission check dan health awal.

        Semua exception dari plugin ditangkap dan dicatat sebagai ``failed``.
        """
        record = self._records.get(name)
        if record is None:
            return None
        if record.state is PluginState.RUNNING:
            return record
        if record.plugin is None or record.manifest is None:
            record.state = PluginState.FAILED
            record.error = "plugin or manifest missing"
            self._record_event("plugin_failed", record, status="error")
            return record

        try:
            for permission in record.manifest.permissions:
                ctx.require_permission(permission)
            record.plugin.start(ctx)
            health = record.plugin.health()
            if not isinstance(health, PluginHealth):
                record.state = PluginState.FAILED
                record.error = "health() must return PluginHealth"
                self._record_event("plugin_failed", record, status="error")
                self._stop_safely(record)
                return record
            record.health = health
            if health.status == "failed":
                record.state = PluginState.FAILED
                record.error = health.detail or "plugin reported failed health"
                self._record_event("plugin_failed", record, status="error")
                self._stop_safely(record)
                return record
            record.state = PluginState.RUNNING
            record.error = ""
            if name not in self._start_order:
                self._start_order.append(name)
            self._record_event("plugin_start", record)
        except Exception as exc:  # noqa: BLE001 — plugin tidak boleh menjatuhkan kernel
            record.state = PluginState.FAILED
            record.error = f"{type(exc).__name__}: {exc}"[:500]
            self._record_event("plugin_failed", record, status="error")
            self._stop_safely(record)
        return record

    def start_all(self, ctx: PluginContext) -> list[PluginRecord]:
        """Start semua plugin yang sudah tervalidasi."""
        results: list[PluginRecord] = []
        for name, record in list(self._records.items()):
            if record.state is PluginState.VALIDATED:
                started = self.start(name, ctx)
                if started is not None:
                    results.append(started)
        return results

    def health(self, name: str) -> PluginRecord | None:
        """Perbarui health satu plugin tanpa menghentikan kernel.

        Health check yang sukses tidak dicatat ke ledger; hanya transisi ke
        ``failed`` yang menghasilkan event ``plugin_failed``.
        """
        record = self._records.get(name)
        if record is None or record.plugin is None:
            return record
        was_failed = record.state is PluginState.FAILED
        try:
            health = record.plugin.health()
            if not isinstance(health, PluginHealth):
                record.state = PluginState.FAILED
                record.error = "health() must return PluginHealth"
                if not was_failed:
                    self._record_event("plugin_failed", record, status="error")
                return record
            record.health = health
            if health.status == "failed":
                record.state = PluginState.FAILED
                record.error = health.detail or "plugin reported failed health"
                if not was_failed:
                    self._record_event("plugin_failed", record, status="error")
        except Exception as exc:  # noqa: BLE001 — health tidak boleh menjatuhkan kernel
            record.state = PluginState.FAILED
            record.error = f"{type(exc).__name__}: {exc}"[:500]
            if not was_failed:
                self._record_event("plugin_failed", record, status="error")
        return record

    def health_all(self) -> list[PluginRecord]:
        """Cek health semua plugin yang berhasil didaftarkan."""
        results: list[PluginRecord] = []
        for record in self.records:
            updated = self.health(record.name)
            if updated is not None:
                results.append(updated)
        return results

    def stop(self, name: str) -> PluginRecord | None:
        """Hentikan satu plugin dengan timeout dan urutan aman."""
        record = self._records.get(name)
        if record is None:
            return None
        if record.plugin is not None:
            error = self._call_stop(record.plugin)
            if error:
                record.state = PluginState.FAILED
                record.error = error
                self._record_event(
                    "plugin_failed",
                    record,
                    status="error",
                    detail={"phase": "stop"},
                )
            else:
                record.state = PluginState.STOPPED
                self._record_event("plugin_stop", record)
        if name in self._start_order:
            self._start_order.remove(name)
        return record

    def stop_all(self) -> list[PluginRecord]:
        """Hentikan semua plugin dalam urutan terbalik dari start."""
        stopped: list[PluginRecord] = []
        for name in reversed(self._start_order.copy()):
            record = self.stop(name)
            if record is not None:
                stopped.append(record)
        return stopped

    def snapshot(self) -> list[dict[str, Any]]:
        """Ringkasan aman untuk doctor; tidak membocorkan secret."""
        records = list(self._records.values()) + self._failed
        return [self._snapshot_record(record) for record in records]

    def _snapshot_record(self, record: PluginRecord) -> dict[str, Any]:
        manifest = record.manifest
        return {
            "name": record.name,
            "version": manifest.version if manifest else "",
            "api_version": manifest.api_version if manifest else 0,
            "entrypoint": manifest.entrypoint if manifest else "",
            "description": manifest.description if manifest else "",
            "capabilities": list(manifest.capabilities) if manifest else [],
            "permissions": list(manifest.permissions) if manifest else [],
            "state": record.state.value,
            "health": record.health.status if record.health else "",
            "health_detail": record.health.detail if record.health else "",
            "error": record.error,
        }

    def _record_discovery_failure(
        self,
        name: str,
        exc: BaseException,
    ) -> PluginRecord:
        record = PluginRecord(
            name=name or "unknown",
            state=PluginState.FAILED,
            error=f"{type(exc).__name__}: {exc}"[:500],
        )
        self._failed.append(record)
        self._record_event(
            "plugin_failed",
            record,
            status="error",
            detail={"phase": "discovery"},
        )
        logger.warning("Plugin discovery gagal untuk %s: %s", record.name, record.error)
        return record

    def _record_event(
        self,
        event: str,
        record: PluginRecord,
        *,
        status: str = "success",
        detail: Mapping[str, Any] | None = None,
    ) -> None:
        """Catat event lifecycle plugin; kegagalan ledger tidak boleh menular."""
        payload: dict[str, Any] = {}
        if record.manifest is not None:
            payload["version"] = record.manifest.version
        payload["state"] = record.state.value
        if record.error:
            payload["error"] = record.error
        if record.health is not None:
            payload["health"] = record.health.status
            if record.health.detail:
                payload["health_detail"] = record.health.detail
        if detail:
            payload.update(detail)
        try:
            record_plugin_event(
                event,
                plugin=record.name,
                status=status,
                detail=payload,
            )
        except Exception as exc:  # noqa: BLE001 — ledger tidak boleh menjatuhkan kernel
            logger.debug("Plugin evidence gagal untuk %s: %s", record.name, exc)

    def _stop_safely(self, record: PluginRecord) -> None:
        if record.plugin is None:
            return
        error = self._call_stop(record.plugin)
        if error:
            logger.warning("Plugin stop setelah gagal start: %s", error)

    def _call_stop(self, plugin: AlfaPlugin) -> str:
        errors: list[Exception] = []

        def target() -> None:
            try:
                plugin.stop()
            except Exception as exc:  # noqa: BLE001 — stop plugin pihak ketiga
                errors.append(exc)

        thread = threading.Thread(
            target=target,
            name="alfa-plugin-stop",
            daemon=True,
        )
        thread.start()
        thread.join(self._stop_timeout)
        if thread.is_alive():
            return f"stop timeout after {self._stop_timeout:.1f}s"
        if errors:
            first = errors[0]
            return f"{type(first).__name__}: {first}"[:500]
        return ""
