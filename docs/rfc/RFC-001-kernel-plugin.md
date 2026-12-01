# RFC-001: Pemisahan Kernel dan Plugin ALFA OS

| Field | Nilai |
|---|---|
| Status | Draft (review kode selesai) |
| Target | 7.0.0 |
| Tanggal | 2026-12-01 |
| Pemilik | Fahmi Alfatah |
| Reviewer | — |
| Supersedes | — |

## 1. Ringkasan

ALFA OS saat ini adalah satu paket Python `alfa/` berisi ±98 ribu baris
(356 file), mencakup runtime, 245 tool, bot Telegram/Discord, dashboard
FastAPI, memory, swarm, integrasi, dan akselerator Rust. Semua kapabilitas
berbagi siklus impor yang sama. Akibatnya:

- import satu modul kecil dapat menarik dependensi berat
  (`import alfa.core` ± 453 ms, 875 modul, karena CLI dan Telegram diimpor
  eager oleh `__init__`);
- plugin dinamis sudah ada (`plugins/*.py` + `plugins/runner.py`), tetapi
  belum punya manifest, `api_version`, entry point, atau lifecycle;
- pemasangan untuk kebutuhan ringan (mis. hanya CLI) tetap berat;
- perubahan pada satu kapabilitas berisiko menyentuh runtime;
- tidak ada batas tegas antara "kernel" dan "produk".

Review kode 2026-12-01 menemukan bahwa **96 dari 111** file `alfa/core` tidak
mengimpor kapabilitas, dan hanya **1 impor level-modul** ke kapabilitas
(`core/apex/__init__.py` → `memory`). Pemisahan kernel karena itu jauh lebih
mungkin dari yang diasumsikan: yang perlu dibalik adalah 15 impor lazy, bukan
seluruh 98 ribu baris. Detail dan keputusan ada di RFC-002.

RFC ini menetapkan pemisahan **kernel runtime** dari **kapabilitas plugin**
tanpa big-bang rewrite. Kode lama tetap dapat diimpor selama masa transisi
7.x melalui shim kompatibilitas.

## 2. Masalah yang Diselesaikan

1. **Coupling impor.** `alfa/core`, `alfa/tools`, `alfa/bot`, dan
   `alfa/dashboard` saling bergantung secara langsung.
2. **Kontrak plugin implisit.** Loader `plugins/*.py` sudah ada, tetapi
   menambah kapabilitas masih berarti menyunting paket inti dan registry
   global; tidak ada manifest, versi API, atau lifecycle.
3. **Distribusi monolitik.** `pip install alfa-ai` menarik seluruh stack
   (Playwright, browser-use, dashboard, media) meski pengguna hanya butuh CLI.
4. **Batas keamanan kabur.** Tool berisiko tinggi berada di proses yang sama
   dengan runtime dan kredensial.
5. **Sulit diuji secara terisolasi.** Test kapabilitas harus mengimpor runtime
   penuh.

## 3. Tujuan

- Menetapkan kernel sebagai unit runtime yang stabil: event loop, scheduler,
  task durable, ledger, permission/capability, config, health, dan storage
  interface.
- Menetapkan **Plugin API v1** yang versioned dan didokumentasikan.
- Memungkinkan paket kapabilitas opsional (Telegram, dashboard, memory,
  swarm, tool domain) dipasang terpisah.
- Menjaga kompatibilitas impor `alfa.*` selama 7.x.
- Menurunkan waktu install dan jumlah dependensi untuk pemakaian minimal.
- Menjaga zero-regression: seluruh tes yang dikoleksi (3.389 saat RFC
  ditulis) tetap lulus.

## 4. Non-Goals

- Rewrite penuh ke Rust.
- Memindahkan seluruh 98 ribu baris dalam satu rilis.
- Mengubah sesi atau perilaku WhatsApp.
- Mengubah skema database secara destruktif.
- Membuat marketplace plugin pada 7.0.
- Menjanjikan isolasi keamanan penuh sebelum Trust Layer v2 selesai.

## 5. Arsitektur Usulan

### 5.1 Kernel

Kernel bertanggung jawab pada hal yang harus selalu ada agar agen bisa
berjalan:

| Modul | Tanggung jawab |
|---|---|
| `kernel.runtime` | event loop, lifecycle, shutdown graceful |
| `kernel.scheduler` | cron, durable task, retry, queue |
| `kernel.ledger` | evidence ledger, run trace, audit |
| `kernel.permissions` | risk tier, capability grant, policy |
| `kernel.config` | env, config pack, secret resolution |
| `kernel.storage` | interface SQLite/Postgres, migrasi |
| `kernel.health` | readiness, metrics, doctor hooks |
| `kernel.plugin` | discovery, manifest, lifecycle |

Kernel **tidak boleh** mengimpor `alfa.tools`, `alfa.bot`, `alfa.dashboard`,
`alfa.swarm`, atau `alfa.integrations`.

### 5.2 Plugin API

Kontrak awal berupa `Protocol`/ABC di `alfa.plugin_api`:

```python
class AlfaPlugin(Protocol):
    manifest: PluginManifest

    def start(self, ctx: PluginContext) -> None: ...
    def stop(self) -> None: ...
    def health(self) -> PluginHealth: ...
```

`PluginContext` menyediakan akses terbatas ke kernel: logger, config,
ledger, scheduler, permission check, dan storage. Plugin tidak menerima
objek global runtime secara langsung.

### 5.3 Paket Kapabilitas

Usulan pemisahan paket (nama final dibahas di §12):

```text
alfa-kernel          # runtime + plugin API, dependensi minimal
alfa-tools-core      # tool file/web/system dasar
alfa-telegram        # bot Telegram
alfa-dashboard       # FastAPI command center
alfa-memory          # vector + graph memory
alfa-swarm           # multi-agent orchestration
alfa-integrations    # Google Drive, WhatsApp bridge, provider tambahan
alfa-ai              # meta-package yang memasang kombinasi umum
```

Untuk 7.0, pemisahan **fisik paket** belum wajib. Yang wajib adalah batas
modul dan kontrak. Pemisahan distribusi dilakukan setelah batas stabil.

### 5.4 Aturan Dependensi

```text
plugin_api  <-  kernel  <-  capabilities  <-  meta-package
```

- `kernel` hanya boleh bergantung pada `plugin_api` dan stdlib/dependensi
  minimal.
- `capabilities` boleh bergantung pada `kernel` dan `plugin_api`.
- Antar-capability tidak boleh impor langsung; komunikasi lewat kernel
  (event bus/registry).
- Siklus impor harus nol, ditegakkan di CI.

## 6. Kontrak Plugin v1

### 6.1 Manifest

Manifest menggunakan TOML di dalam paket:

```toml
[plugin]
name = "alfa-telegram"
version = "7.0.0"
api_version = "1"
entrypoint = "alfa_telegram.plugin:TelegramPlugin"
capabilities = ["chat.telegram", "command.basic"]
permissions = ["network.telegram", "storage.read"]

[plugin.config]
token_env = "TELEGRAM_BOT_TOKEN"
```

### 6.2 Discovery

- Entry point group: `alfa.plugins`.
- Urutan: discover → validasi manifest → cek `api_version` → load →
  `start(ctx)` → health.
- Plugin yang gagal validasi tidak boleh menjatuhkan kernel; statusnya
  `failed` dan tercatat di ledger.

### 6.3 Permission

Setiap plugin mendeklarasikan permission yang dibutuhkan. Kernel menolak
`start()` jika permission belum diberikan. Tool berisiko HIGH/CRITICAL tetap
melewati capability grant yang sudah ada.

### 6.4 Versioning

- `api_version` berupa integer mayor (`1`).
- Penambahan field opsional tidak menaikkan versi.
- Perubahan breaking menaikkan `api_version`; kernel mendukung minimal satu
  versi sebelumnya selama satu major release.
- Deprecation diberi peringatan minimal satu minor release.

## 7. Rencana Migrasi

| Fase | Isi | Rilis |
|---|---|---|
| 0 | RFC, inventaris impor, dependency graph, baseline tes | sekarang |
| 1 | Ekstrak `plugin_api` + adapter shim, tanpa pindah file | 7.0-alpha |
| 2 | Perkenalkan namespace `alfa.kernel`, re-export dari lokasi lama | 7.0-beta |
| 3 | Pindahkan modul runtime ke balik shim; capabilities tetap di tempat | 7.0-rc |
| 4 | Pisahkan ekstra opsional dan discovery plugin | 7.1 |
| 5 | Deprecate impor lama, hapus di 8.0 | 7.x |

Setiap fase harus lolos seluruh suite dan tidak mengubah kontrak API publik
yang sudah didokumentasikan.

## 8. Kompatibilitas

- Impor lama seperti `from alfa.core.brain import ...` tetap bekerja di 7.x
  melalui re-export.
- Entry point yang sudah ada (`alfa`, `alfa-cli`, `alfa-agent`, `alfa-mcp`)
  tidak berubah.
- Feature flag `ALFA_KERNEL_PLUGINS=0` memaksa jalur monolitik lama.
- Skema database tidak berubah di 7.0; migrasi storage ditunda ke 7.1.
- Perilaku WhatsApp tidak disentuh.

## 9. Risiko dan Mitigasi

| Risiko | Mitigasi |
|---|---|
| Siklus impor saat ekstraksi | import-linter di CI; fase 1 tanpa pindah file |
| Test churn besar | shim + re-export; suite tetap jalan tanpa perubahan |
| Overhead plugin | lazy load; benchmark import time |
| Plugin berbahaya | permission manifest + capability grant + sandbox bertahap |
| Paket terpecah terlalu dini | tunda pemisahan fisik sampai batas stabil |
| Regresi tersembunyi | zero-regression gate; bandingkan hasil suite per fase |

## 10. Metrik Keberhasilan

- 0 siklus impor pada graf `alfa.kernel`.
- Waktu import kernel < 300 ms di mesin referensi. Baseline `alfa.core`
  saat ini ± 453 ms karena `__init__` eager; item A0 di RFC-002 menurunkan
  biaya ini sebelum kernel namespace diukur.
- `pip install alfa-kernel` menarik < 20 dependensi langsung (setelah
  pemisahan fisik di 7.1).
- Plugin load < 1 detik per plugin.
- 100% tool mutasi tercatat di evidence ledger.
- Seluruh tes lama lulus tanpa perubahan perilaku.
- Coverage tidak turun; target 7.x naik dari 79% ke 85%.

## 11. Rollback

- Feature flag `ALFA_KERNEL_PLUGINS=0` mengembalikan jalur monolitik.
- Shim impor tetap tersedia sepanjang 7.x.
- Tidak ada migrasi database di 7.0, sehingga rollback tidak memerlukan
  restore data.
- Setiap fase dirilis sebagai tag terpisah (`7.0.0-alpha.N`) agar rollback
  cukup menunjuk tag sebelumnya.

## 12. Pertanyaan Terbuka

1. Nama paket: `alfa-kernel` terpisah atau namespace `alfa.kernel` di paket
   yang sama untuk 7.0?
2. Format manifest: TOML di dalam paket, atau file `alfa-plugin.toml` di root
   proyek?
3. Batas sandbox: proses terpisah, container, atau in-process dengan
   permission ketat?
4. Apakah dashboard ikut kernel atau tetap kapabilitas opsional?
5. Siapa yang memiliki kontrak `plugin_api` setelah 7.0?

Kelima pertanyaan di atas sudah dijawab dan disetujui pada 2026-12-01;
keputusan final ada di **RFC-002 §2**. RFC-002 juga memuat scope
7.0.0-alpha dan kriteria penerimaannya.

## 13. Referensi

- `docs/rfc/RFC-002-plugin-api-v1.md` — kontrak plugin dan scope alpha.
- `docs/ARCHITECTURE.md` — peta repo dan service.
- `docs/OPERATIONS.md` — health, backup, deploy.
- `alfa/core/apex/` — lima pilar kognisi.
- `alfa/tools/registry.py` — registry 245 tool.
- `alfa/core/db/` — storage dan ledger saat ini.
- `plugins/__init__.py`, `plugins/runner.py` — sistem plugin dinamis saat ini.
