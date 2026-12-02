"""Contoh plugin ALFA Plugin API v1.

Plugin ini sengaja minimal: hanya menunjukkan manifest, lifecycle
``start``/``stop``, dan ``health`` tanpa menyentuh jaringan atau database.
Salin pola ini ke paket plugin Anda sendiri.
"""

from __future__ import annotations

from alfa.plugin_api import PluginContext, PluginHealth, PluginManifest


class HelloPlugin:
    """Plugin contoh yang idempoten dan aman dihentikan kapan saja."""

    manifest = PluginManifest(
        name="hello.plugin",
        version="1.0.0",
        entrypoint="alfa_hello:HelloPlugin",
        capabilities=(),
        permissions=(),
        description="Contoh plugin minimal: start, stop, health.",
    )

    def __init__(self) -> None:
        self._ctx: PluginContext | None = None
        self._started = False

    def start(self, ctx: PluginContext) -> None:
        """Simpan context dan tandai plugin berjalan (idempoten)."""
        if self._started:
            return
        self._ctx = ctx
        self._started = True
        ctx.log("info", "hello.plugin started")

    def stop(self) -> None:
        """Lepaskan context; aman dipanggil saat plugin belum start."""
        self._ctx = None
        self._started = False

    def health(self) -> PluginHealth:
        """Laporkan kesehatan tanpa efek samping."""
        if self._started:
            return PluginHealth(status="ok", detail="siap")
        return PluginHealth(status="degraded", detail="belum dimulai")
