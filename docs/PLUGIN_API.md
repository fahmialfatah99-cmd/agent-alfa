# Plugin API v1 (Alpha)

Dokumen ini menjelaskan kontrak plugin ALFA untuk rilis **7.0.0-alpha**
(RFC-002). Kontraknya sengaja kecil dan stabil; perubahan breaking setelah
7.0 wajib melalui RFC baru.

## Ringkasan

| Komponen | Lokasi |
|---|---|
| Kontrak publik | `alfa/plugin_api/__init__.py` |
| Namespace kernel | `alfa/kernel/__init__.py` |
| Registry + adapter legacy | `alfa/kernel/plugins.py` |
| Event lifecycle | `alfa/core/db/evidence.py` |
| Contoh plugin | `examples/plugins/hello/` |

`alfa.plugin_api` hanya bergantung pada stdlib. Mengimpornya tidak menarik
`telegram`, `requests`, `alfa.tools`, `alfa.bot`, `alfa.dashboard`,
`alfa.swarm`, `alfa.mcp`, maupun `alfa.memory`.

## Kontrak

```python
from alfa.plugin_api import PluginHealth, PluginManifest

class MyPlugin:
    manifest = PluginManifest(
        name="contoh.plugin",
        version="1.0.0",
        entrypoint="paket.modul:MyPlugin",
        capabilities=("filesystem.read",),
        permissions=("tools.execute",),
        description="Contoh plugin ALFA",
    )

    def start(self, ctx):
        ...

    def stop(self):
        ...

    def health(self):
        return PluginHealth(status="ok")
```

### Manifest

| Field | Aturan |
|---|---|
| `name` | `^[a-z][a-z0-9_.-]{2,63}$`, unik dalam satu registry |
| `version` | SemVer `MAJOR.MINOR.PATCH` (boleh suffix `-rc.1`/`+build`) |
| `entrypoint` | Format `module:attribute` |
| `api_version` | Default `1`; kernel hanya menerima versi yang didukung |
| `capabilities` | Tuple string unik, boleh kosong |
| `permissions` | Tuple string unik, boleh kosong |
| `description` | String, dipakai doctor/snapshot |

`validate_manifest()` memeriksa semua aturan di atas dan mengembalikan
objek manifest yang sama bila valid. Registry memanggilnya sebelum plugin
didaftarkan.

### Lifecycle

1. **discover** — entry point grup `alfa.plugins` dimuat.
2. **validate** — manifest diperiksa; duplikat ditolak.
3. **permission check** — setiap permission diminta lewat `ctx`.
4. **start** — `plugin.start(ctx)` dipanggil.
5. **health** — `plugin.health()` harus mengembalikan `PluginHealth`.
6. **stop** — dipanggil berurutan terbalik saat shutdown, dengan timeout.

Aturan yang dijamin kernel:

- `start()` idempoten terhadap pemanggilan ganda.
- `stop()` aman dipanggil saat plugin belum pernah start.
- `health()` bebas efek samping dan tidak melakukan I/O jaringan.
- Exception dari plugin tidak boleh menjatuhkan kernel; state menjadi
  `failed` dan error dicatat.
- `stop()` yang menggantung dibatasi timeout (default 5 detik).

## Mengaktifkan registry

Registry dan discovery **nonaktif secara default**. Loader lama di
`plugins/*.py` tetap menjadi jalur utama saat flag mati.

```bash
export ALFA_KERNEL_PLUGINS=1
```

Saat aktif:

```python
from alfa.kernel import PluginRegistry

registry = PluginRegistry()
registry.discover_entry_points()
records = registry.start_all(ctx)
...
registry.stop_all()
```

`PluginRegistry.discover_legacy_tools()` membungkus fungsi dynamic plugin
lama sebagai `LegacyFunctionPlugin` dengan manifest sintetis
(`legacy.dynamic_tool`, permission `tools.execute`). Fungsi aslinya tetap
dieksekusi oleh loader lama; adapter hanya menyediakan lifecycle dan
metadata.

## Context plugin

Kernel tidak memberikan objek global, koneksi database mentah, atau runtime
penuh. Semua akses lewat `PluginContext`:

| Method | Kegunaan |
|---|---|
| `get_config(key, default)` | Baca konfigurasi plugin |
| `require_permission(permission)` | Minta permission; raise bila ditolak |
| `record_evidence(action, ...)` | Catat bukti aksi plugin |
| `schedule_once(name, delay, payload)` | Jadwalkan task durable |
| `log(level, message)` | Log terstruktur lewat kernel |

## Evidence lifecycle

Saat registry aktif, event berikut dicatat ke `evidence_ledger` yang sudah
ada — tanpa migrasi skema:

| Event | Kapan |
|---|---|
| `plugin_start` | `start()` + health awal sukses |
| `plugin_stop` | `stop()` sukses |
| `plugin_failed` | permission/start/health gagal, stop gagal/timeout, discovery gagal |

Baris memakai `tool=plugin:<nama>` dan `action=<event>`. Detail diringkas
dan diredaksi sebelum disimpan. Kegagalan menulis ledger tidak pernah
menggagalkan lifecycle plugin.

Health check yang sukses tidak dicatat agar ledger tidak membengkak.
Kegagalan health hanya dicatat sekali saat transisi ke `failed`.

## Doctor

```bash
alfa doctor          # teks
alfa doctor --json   # JSON untuk otomasi
```

Saat flag mati, doctor melaporkan API version dan jumlah plugin legacy.
Saat flag aktif, doctor melakukan discovery entry point tanpa `start`, lalu
menampilkan jumlah plugin, API version, state, dan health. Tidak ada nilai
secret yang dicetak.

## Contoh dan pemasangan

Contoh lengkap ada di [`examples/plugins/hello/`](https://github.com/fahmialfatah99-cmd/agent-alfa/tree/master/examples/plugins/hello):

```bash
cd examples/plugins/hello
pip install -e .
export ALFA_KERNEL_PLUGINS=1
alfa doctor
```

`pyproject.toml` contoh mendaftarkan entry point:

```toml
[project.entry-points."alfa.plugins"]
hello = "alfa_hello:HelloPlugin"
```

## Batas yang jujur

- Alpha belum memisahkan distribusi fisik `alfa-kernel`; semua masih dalam
  paket `alfa-ai`.
- Belum ada implementasi `PluginContext` produksi di alpha; registry
  menerima context dari pemanggil/embedder.
- Container isolation belum default-on. Plugin berjalan di proses kernel.
- Belum ada hot reload, marketplace, signature audit trail, atau sandbox
  jaringan khusus plugin.
- Memory v2, Swarm v2, dan local-first provider adalah scope 7.1/7.2.
- Perubahan breaking pada `alfa.plugin_api` wajib melalui RFC baru.
