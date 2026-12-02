# RFC-002: Plugin API v1 dan Scope 7.0.0-alpha

| Field | Nilai |
|---|---|
| Status | Accepted — disetujui 2026-12-01 |
| Target | 7.0.0-alpha |
| Tanggal | 2026-12-01 |
| Bergantung pada | RFC-001 |
| Pemilik | Fahmi Alfatah |
| Reviewer | — |

## 1. Ringkasan

RFC ini menjawab pertanyaan terbuka RFC-001 dan menetapkan isi rilis
**7.0.0-alpha**. Fokusnya bukan memindahkan 98 ribu baris, melainkan:

1. mengunci kontrak `alfa.plugin_api` v1;
2. menambahkan namespace `alfa.kernel` sebagai re-export modul stabil;
3. menghapus biaya cold-start dari `__init__` yang terlalu eager;
4. menyambungkan plugin lama (`plugins/*.py`) lewat adapter, bukan sistem baru;
5. menegakkan batas kernel di CI.

Alpha belum memisahkan distribusi fisik, belum menjadikan container sebagai
sandbox default, dan belum menyentuh Memory v2/Swarm v2/local-first.

## 2. Keputusan atas Pertanyaan RFC-001

| Pertanyaan RFC-001 | Keputusan | Alasan |
|---|---|---|
| Nama paket: `alfa-kernel` terpisah atau namespace? | **Satu distribusi `alfa-ai`** untuk 7.0, dengan namespace `alfa.kernel` + `alfa.plugin_api`. Pemisahan fisik ditunda ke 7.1. | Entry point (`alfa`, `alfa-agent`, `alfa-mcp`) dan 3.389 tes tetap utuh; tidak ada churn packaging di alpha. |
| Format manifest: TOML atau file root? | **Manifest Python** (`PluginManifest`) + entry point `[project.entry-points."alfa.plugins"]`. Tidak ada TOML plugin terpisah. | Sistem plugin dinamis yang sudah ada menulis satu file `.py`; TOML terpisah akan memutus self-evolution dan menambah dua sumber kebenaran. |
| Batas sandbox: proses, container, atau in-process? | **Subprocess + rlimit** tetap default 7.0; container opt-in dan default-on ditargetkan 7.1. Fallback in-process tidak boleh menelan error sandbox untuk tool HIGH/CRITICAL. | `plugins/runner.py` sudah berjalan dan teruji; container butuh image, distribusi, dan kebijakan network yang belum diputuskan. |
| Dashboard ikut kernel? | **Bukan kernel.** Dashboard adalah capability plugin. | Dashboard mengimpor 12 dari 15 paket kapabilitas; memasukkannya ke kernel akan membalik arah dependensi. |
| Siapa pemilik `plugin_api`? | **Fahmi Alfatah**, perubahan breaking setelah 7.0 wajib melalui RFC baru. | Kontrak publik butuh satu pemilik yang jelas. |

Kelima keputusan di atas disetujui Fahmi pada 2026-12-01. RFC-001 §12
diperbarui untuk menunjuk ke sini, dan RFC-002 berstatus **Accepted**.

## 3. Temuan Review Kode (2026-12-01)

### 3.1 Skala dan batas

- `alfa/` berisi **356 file** (355 Python + 2 config pack) dan **97.984 baris**.
- **96 dari 111** file `alfa/core` tidak mengimpor kapabilitas sama sekali.
- Hanya **1 impor level-modul** dari `alfa/core` ke kapabilitas:
  `alfa/core/apex/__init__.py` → `alfa.memory.vector`.
- **15 file** `alfa/core` memiliki impor kapabilitas **lazy** (di dalam fungsi),
  terutama `brain/tool_exec.py`, `perm/gate.py`, `db/connection.py`,
  `notification.py`, dan `cli/providers_catalog.py`.
- Artinya, pemisahan kernel jauh lebih mungkin dari yang diasumsikan RFC-001:
  yang perlu dibalik adalah 15 titik lazy, bukan 97 ribu baris.

### 3.2 Cold start

- `import alfa` ± **0 ms** (hanya metadata).
- `import alfa.core` ± **453 ms**, menarik **875 modul**.
- Penyebab utama:
  - `alfa/core/__init__.py` mengimpor `alfa.core.cli` secara eager
    (± 292 ms; `requests` ± 125 ms);
  - `alfa/core/perm/__init__.py` mengimpor `gate` secara eager
    (± 164 ms; `telegram` ± 140 ms).
- Target RFC-001 “import kernel < 300 ms” **tidak mungkin** dicapai tanpa
  membuat `__init__` tersebut lazy. Ini pekerjaan berisiko rendah dengan
  dampak besar, dan harus menjadi item pertama alpha.

### 3.3 Plugin yang sudah ada

Sistem plugin saat ini bukan greenfield:

- `plugins/__init__.py`: discovery file `plugins/*.py`, hot-load, registry
  runtime, tabel `dynamic_plugins`, serta tool `create_and_register_plugin`.
- `plugins/runner.py`: eksekusi subprocess dengan `RLIMIT_AS`/`RLIMIT_CPU`,
  stdout dialihkan, hasil JSON satu baris.
- `ALFA_PLUGIN_SANDBOX` default **true** di POSIX.

Kekurangannya:

- tidak ada manifest, `api_version`, entry point, atau lifecycle;
- `execute_plugin_direct()` melakukan **fallback in-process** saat sandbox
  gagal — celah keamanan untuk tool berisiko tinggi;
- tidak ada status health/failed yang tercatat.

RFC-002 memperbaiki kontrak dan observability-nya, bukan mengganti loader.

### 3.4 Trust Layer yang sudah ada

- `alfa/core/db/evidence.py`: tabel `evidence_ledger`, hash SHA-256 per file,
  retensi, mode `off`/`shadow`/`on`.
- `alfa/core/perm/capabilities.py`: grant berbatas waktu/pakai, mode default
  `shadow`.
- `alfa/core/db/durable_tasks.py`: task durable, checkpoint, resume.

Yang belum ada: hash berantai antar-langkah (chain-of-custody), signature,
dan bukti lifecycle plugin. Chain hash/signature ditunda ke Trust Layer v2
(7.1) karena memerlukan perubahan skema; alpha hanya menambah event lifecycle
ke tabel yang sama tanpa migrasi.

## 4. Kontrak Plugin API v1

### 4.1 Manifest

```python
from dataclasses import dataclass

PLUGIN_API_VERSION = 1


@dataclass(frozen=True, slots=True)
class PluginManifest:
    name: str
    version: str
    entrypoint: str
    api_version: int = PLUGIN_API_VERSION
    capabilities: tuple[str, ...] = ()
    permissions: tuple[str, ...] = ()
    description: str = ""
```

Aturan validasi:

- `name`: `^[a-z][a-z0-9_.-]{2,63}$`, harus unik.
- `version`: semver `MAJOR.MINOR.PATCH` (suffix boleh).
- `entrypoint`: format `module:attribute`.
- `api_version`: harus sama dengan versi yang didukung kernel.
- `capabilities`/`permissions`: string non-kosong, tanpa duplikat.

### 4.2 Health

```python
from typing import Literal


@dataclass(frozen=True, slots=True)
class PluginHealth:
    status: Literal["ok", "degraded", "failed"]
    detail: str = ""
```

Plugin **wajib** mengembalikan health tanpa efek samping dan tanpa I/O
jaringan. Kegagalan health tidak boleh menghentikan kernel.

### 4.3 Context

```python
from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class PluginContext(Protocol):
    plugin_name: str

    def get_config(self, key: str, default: str | None = None) -> str | None: ...

    def require_permission(self, permission: str) -> None: ...

    def record_evidence(
        self,
        action: str,
        *,
        status: str = "success",
        path: str = "",
        sha256: str = "",
        detail: Mapping[str, Any] | None = None,
    ) -> None: ...

    def schedule_once(
        self,
        name: str,
        delay_seconds: int,
        payload: Mapping[str, Any] | None = None,
    ) -> str: ...

    def log(self, level: str, message: str) -> None: ...
```

Kernel **tidak** memberikan objek global, koneksi database mentah, atau
runtime penuh. Semua akses lewat method di atas agar bisa diaudit dan di-mock.

### 4.4 Protocol plugin

```python
@runtime_checkable
class AlfaPlugin(Protocol):
    manifest: PluginManifest

    def start(self, ctx: PluginContext) -> None: ...

    def stop(self) -> None: ...

    def health(self) -> PluginHealth: ...
```

`start()` harus idempoten terhadap pemanggilan ganda; `stop()` harus aman
dipanggil saat plugin belum pernah start.

### 4.5 Lifecycle dan error

Urutan: **discover → validate → permission check → start → health**.

- Plugin yang gagal validasi tidak di-load; status `failed` dicatat.
- Exception di `start()`/`health()`/`stop()` tidak boleh keluar dari kernel.
- `stop()` dipanggil dalam urutan terbalik saat shutdown, dengan timeout.
- Error diklasifikasikan:
  - `PluginValidationError` — manifest/entry point tidak valid;
  - `PluginPermissionError` — permission tidak diberikan;
  - `PluginStartError` — kegagalan saat start.

### 4.6 Versioning

- `api_version` berupa integer; kernel 7.x mendukung `1` (dan `2` saat ada).
- Penambahan field opsional atau method opsional tidak menaikkan versi.
- Perubahan breaking menaikkan `api_version`; versi lama didukung minimal
  satu major release dan diberi peringatan deprecation satu minor sebelum
  dihapus.

## 5. Integrasi dengan Plugin Lama

`plugins/*.py` tetap menjadi format yang didukung. Adapter baru:

```python
class LegacyFunctionPlugin:
    """Membungkus satu fungsi dynamic plugin sebagai AlfaPlugin."""

    def __init__(self, name: str, fn: Callable[..., Any], description: str = ""):
        self.manifest = PluginManifest(
            name=name,
            version="0.0.0",
            entrypoint=f"plugins.{name}:{name}",
            capabilities=("legacy.dynamic_tool",),
            permissions=("tools.execute",),
            description=description,
        )
        self._fn = fn
```

- `load_all_plugin_tools()` dan `execute_plugin_direct()` tetap bekerja.
- Discovery entry point hanya aktif saat `ALFA_KERNEL_PLUGINS=1`.
- Tabel `dynamic_plugins` tidak berubah di alpha; tidak ada migrasi.
- Plugin lama yang tidak punya manifest mendapat manifest sintetis; tidak
  ada pemaksaan rewrite.

## 6. Scope 7.0.0-alpha

| ID | Deliverable | File utama | Kriteria selesai |
|---|---|---|---|
| A0 | Lazy `__init__` + import budget | `alfa/core/__init__.py`, `alfa/core/perm/__init__.py`, `scripts/check_import_budget.py` | `import alfa.core` tidak menarik `telegram`/`requests`/`alfa.core.cli`; `import alfa.kernel` < 300 ms di mesin referensi |
| A1 | Paket `alfa/plugin_api` | `alfa/plugin_api/__init__.py` | Protocol, manifest, health, error, validator + unit test |
| A2 | Namespace `alfa/kernel` | `alfa/kernel/__init__.py` | Re-export hanya modul stabil; tidak mengimpor kapabilitas |
| A3 | Registry + adapter | `alfa/kernel/plugins.py` | Entry point discovery + `LegacyFunctionPlugin`; feature flag |
| A4 | Evidence lifecycle | `alfa/core/db/evidence.py`, kernel registry | Event `plugin_start`/`plugin_stop`/`plugin_failed` tercatat tanpa migrasi |
| A5 | `alfa doctor` plugin info | `alfa/core/cli/doctor.py` | Menampilkan jumlah plugin, API version, status health |
| A6 | Dokumentasi + contoh | `docs/PLUGIN_API.md`, `examples/plugins/hello/` | Contoh plugin start/stop/health + cara memasang |
| A7 | Gate batas kernel | `scripts/check_kernel_boundary.py`, CI | 0 impor level-modul dari kernel/plugin_api ke kapabilitas |

Alpha **tidak** mencakup A0 versi fisik paket, pemindahan file, container
default-on, atau perubahan skema database.

## 7. Kriteria Penerimaan Alpha

1. Seluruh 3.389 tes lulus tanpa perubahan perilaku saat
   `ALFA_KERNEL_PLUGINS=0`.
2. `python -c "import alfa.kernel"` tidak memuat `telegram`, `requests`,
   `alfa.tools`, `alfa.bot`, `alfa.dashboard`, `alfa.swarm`, `alfa.mcp`,
   atau `alfa.memory` di `sys.modules`.
3. Import kernel < 300 ms di mesin referensi (Fahmi: 4 core, 11 GB RAM);
   CI memakai batas longgar 1.000 ms plus larangan modul di atas.
4. `scripts/check_kernel_boundary.py` menemukan 0 pelanggaran level-modul.
5. Contoh plugin berhasil start/stop/health; plugin yang sengaja gagal tidak
   menjatuhkan kernel.
6. `alfa doctor` menampilkan plugin dan statusnya tanpa membocorkan secret.
7. `mkdocs build --strict` lulus; `ruff`, `mypy`, dan seluruh gate CI hijau.
8. Tidak ada perubahan pada `wa-sheets-bot`, sesi WhatsApp, atau skema DB.

## 8. Non-Goals Alpha

- Pemisahan fisik `alfa-kernel`/`alfa-telegram`/`alfa-dashboard`.
- Memindahkan 98 ribu baris atau menulis ulang modul.
- Container isolation default-on dan signature audit trail.
- Local-first provider, Memory v2, Swarm v2, marketplace plugin.
- Perubahan perilaku bot Telegram/Discord/WhatsApp.
- Migrasi database destruktif.

## 9. Urutan PR dan Rollback

| PR | Isi | Risiko |
|---|---|---|
| PR-A | A0 lazy init + import budget | Sedang — menyentuh `__init__` publik, tetapi perilaku import dipertahankan |
| PR-B | A1 `plugin_api` + A2 `kernel` | Rendah — aditif, belum dipakai runtime |
| PR-C | A3 registry/adapter + A4 evidence | Sedang — hanya aktif dengan feature flag |
| PR-D | A5 doctor + A6 docs + A7 gate | Rendah |

Status implementasi (2026-12-02): PR-A (#28), PR-B (#29/#30), PR-C
(#31/#32), dan PR-D (#33) sudah merge. Scope A0–A7 selesai; pemisahan
distribusi fisik dan container default-on tetap ditunda ke 7.1.

Rollback:

- `ALFA_KERNEL_PLUGINS=0` mengembalikan jalur lama.
- `alfa/plugin_api` dan `alfa/kernel` aditif; bisa dihapus tanpa migrasi.
- Tidak ada perubahan skema database di alpha.
- Setiap PR dapat di-revert independen.

## 10. Risiko

| Risiko | Mitigasi |
|---|---|
| Lazy `__init__` memutus `from alfa.core import cli` | `__getattr__` + tes kompatibilitas impor; bandingkan `sys.modules` sebelum/sesudah |
| API terlalu sempit untuk plugin nyata | Validasi dengan 2 adapter: dynamic plugin dan satu plugin file lama |
| Registry menambah cold start | Discovery lazy; hanya saat flag aktif |
| Event lifecycle membanjiri ledger | Hanya start/stop/failed, bukan setiap health check; retensi ledger sudah ada |
| Boundary gate terlalu ketat saat transisi | Alpha menegakkan level-modul; 15 impor lazy dicatat sebagai utang, bukan dilarang |
| Fallback in-process tetap ada | Didokumentasikan sebagai known gap; hardening di 7.1 |

## 11. Keputusan yang Disetujui

Disetujui Fahmi pada 2026-12-01:

1. Satu distribusi `alfa-ai` di 7.0, pemisahan fisik di 7.1.
2. Manifest Python + entry point, bukan TOML plugin terpisah.
3. Lazy `__init__` untuk `alfa.core` dan `alfa.core.perm` sebagai item A0.
4. Container default-on ditunda ke 7.1; alpha tetap subprocess + rlimit.
5. Daftar A0–A7 dan kriteria penerimaan di §6–§7.

## 12. Referensi

- `docs/rfc/RFC-001-kernel-plugin.md`
- `plugins/__init__.py`, `plugins/runner.py`
- `alfa/core/perm/capabilities.py`
- `alfa/core/db/evidence.py`, `alfa/core/db/durable_tasks.py`
- `alfa/core/__init__.py`, `alfa/core/perm/__init__.py`
