"""Kontrak publik Plugin API v1 untuk ALFA (RFC-002).

Paket ini sengaja **hanya bergantung pada stdlib**. Ia mendefinisikan bentuk
manifest, health, context, dan protocol plugin yang dipakai kernel serta
capability. Tidak ada impor ke ``alfa.core``, ``plugins``, atau dependensi
runtime lain di sini.

Kontrak ini aditif: loader lama (``plugins/*.py``) tetap bekerja, dan adapter
serta registry baru menyusul di A3. Perubahan breaking pada paket ini wajib
melalui RFC baru.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal, Protocol, runtime_checkable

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
    "validate_manifest",
]

#: Versi kontrak Plugin API yang dipahami kernel 7.x.
PLUGIN_API_VERSION = 1

#: Semua versi API yang masih didukung. Naikkan saat ada versi baru.
SUPPORTED_PLUGIN_API_VERSIONS = frozenset({PLUGIN_API_VERSION})

#: Status kesehatan yang boleh dilaporkan plugin.
HealthStatus = Literal["ok", "degraded", "failed"]

_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_.-]{2,63}$")
_VERSION_PATTERN = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)
_ENTRYPOINT_PATTERN = re.compile(
    r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*:[A-Za-z_]\w*$"
)


class PluginError(Exception):
    """Kesalahan dasar untuk lifecycle plugin."""


class PluginValidationError(PluginError):
    """Manifest atau entry point plugin tidak valid."""


class PluginPermissionError(PluginError):
    """Permission yang diminta plugin tidak diberikan kernel."""


class PluginStartError(PluginError):
    """Plugin gagal saat menjalani ``start()``."""


class PluginState(StrEnum):
    """Status lifecycle plugin yang dicatat registry.

    ``VALIDATED`` berarti manifest lolos validasi; ``RUNNING`` berarti
    ``start()`` dan pengecekan health awal berhasil. Plugin yang gagal di
    tahap mana pun masuk ke ``FAILED``.
    """

    DISCOVERED = "discovered"
    VALIDATED = "validated"
    RUNNING = "running"
    STOPPED = "stopped"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class PluginManifest:
    """Metadata yang mendeskripsikan satu plugin.

    Manifest dibuat oleh plugin dan divalidasi kernel sebelum plugin
    dijalankan. ``name`` harus unik di dalam satu registry.
    """

    name: str
    version: str
    entrypoint: str
    api_version: int = PLUGIN_API_VERSION
    capabilities: tuple[str, ...] = ()
    permissions: tuple[str, ...] = ()
    description: str = ""


@dataclass(frozen=True, slots=True)
class PluginHealth:
    """Hasil pengecekan kesehatan plugin.

    ``health()`` wajib bebas efek samping dan tidak boleh melakukan I/O
    jaringan. Kegagalan health tidak boleh menghentikan kernel.
    """

    status: HealthStatus
    detail: str = ""


@runtime_checkable
class PluginContext(Protocol):
    """Akses terbatas yang diberikan kernel kepada plugin.

    Kernel tidak memberikan objek global, koneksi database mentah, atau
    runtime penuh. Semua akses lewat method di bawah agar bisa diaudit dan
    di-mock.
    """

    plugin_name: str

    def get_config(self, key: str, default: str | None = None) -> str | None:
        """Baca konfigurasi plugin, dengan nilai default opsional."""
        ...

    def require_permission(self, permission: str) -> None:
        """Minta permission; raise bila tidak diberikan."""
        ...

    def record_evidence(
        self,
        action: str,
        *,
        status: str = "success",
        path: str = "",
        sha256: str = "",
        detail: Mapping[str, Any] | None = None,
    ) -> None:
        """Catat bukti lifecycle/aksi plugin ke evidence ledger."""
        ...

    def schedule_once(
        self,
        name: str,
        delay_seconds: int,
        payload: Mapping[str, Any] | None = None,
    ) -> str:
        """Jadwalkan satu task durable dan kembalikan id-nya."""
        ...

    def log(self, level: str, message: str) -> None:
        """Tulis log terstruktur melalui kernel."""
        ...


@runtime_checkable
class AlfaPlugin(Protocol):
    """Protocol yang harus dipenuhi setiap plugin ALFA.

    ``start()`` harus idempoten terhadap pemanggilan ganda. ``stop()`` harus
    aman dipanggil saat plugin belum pernah start.
    """

    manifest: PluginManifest

    def start(self, ctx: PluginContext) -> None:
        """Mulai plugin dengan context terbatas dari kernel."""
        ...

    def stop(self) -> None:
        """Hentikan plugin dan lepaskan resource-nya."""
        ...

    def health(self) -> PluginHealth:
        """Laporkan kesehatan tanpa efek samping."""
        ...


def _validate_string_tuple(
    value: Any,
    field: str,
    errors: list[str],
) -> None:
    if not isinstance(value, tuple):
        errors.append(f"{field} must be a tuple of strings")
        return
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str) or not item.strip():
            errors.append(f"{field} must contain only non-empty strings")
            continue
        if item in seen:
            errors.append(f"{field} contains duplicate {item!r}")
        seen.add(item)


def validate_manifest(
    manifest: PluginManifest,
    *,
    supported_api_versions: Collection[int] = SUPPORTED_PLUGIN_API_VERSIONS,
    existing_names: Collection[str] = (),
) -> PluginManifest:
    """Validasi manifest dan kembalikan objek yang sama bila valid.

    Args:
        manifest: Manifest yang akan divalidasi.
        supported_api_versions: Versi API yang diterima kernel. Default-nya
            hanya :data:`PLUGIN_API_VERSION`.
        existing_names: Nama plugin yang sudah terdaftar, untuk menegakkan
            keunikan. Registry yang memanggil fungsi ini mengisinya.

    Raises:
        PluginValidationError: Bila satu atau lebih aturan manifest dilanggar.
    """
    if not isinstance(manifest, PluginManifest):
        msg = "manifest must be a PluginManifest instance"
        raise PluginValidationError(msg)

    errors: list[str] = []

    if not isinstance(manifest.name, str) or not _NAME_PATTERN.fullmatch(
        manifest.name
    ):
        errors.append("name must match ^[a-z][a-z0-9_.-]{2,63}$")
    elif manifest.name in existing_names:
        errors.append(f"name {manifest.name!r} is already registered")

    if not isinstance(manifest.version, str) or not _VERSION_PATTERN.fullmatch(
        manifest.version
    ):
        errors.append("version must be a semver MAJOR.MINOR.PATCH string")

    if not isinstance(manifest.entrypoint, str) or not _ENTRYPOINT_PATTERN.fullmatch(
        manifest.entrypoint
    ):
        errors.append("entrypoint must use the module:attribute format")

    if isinstance(manifest.api_version, bool) or not isinstance(
        manifest.api_version, int
    ):
        errors.append("api_version must be an integer")
    elif manifest.api_version not in supported_api_versions:
        supported = ", ".join(str(v) for v in sorted(supported_api_versions))
        errors.append(
            f"api_version {manifest.api_version} is not supported "
            f"(supported: {supported})"
        )

    _validate_string_tuple(manifest.capabilities, "capabilities", errors)
    _validate_string_tuple(manifest.permissions, "permissions", errors)

    if not isinstance(manifest.description, str):
        errors.append("description must be a string")

    if errors:
        msg = "invalid plugin manifest: " + "; ".join(errors)
        raise PluginValidationError(msg)
    return manifest
