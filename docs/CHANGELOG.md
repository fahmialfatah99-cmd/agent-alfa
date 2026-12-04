<!-- COPY SINKRON dari /CHANGELOG.md — jangan edit manual; jalankan scripts/build_docs.py -->

# Changelog

All notable changes to the ALFA Agent project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Ditambahkan

- **7.1.0 — Local-first & Memory v2 (RFC-003, bertahap)**:
  - `alfa.core.local_first`: kontrak policy `off|prefer|strict`, check
    `Local-first` di `alfa doctor`, dan peringatan bahwa
    `ALFA_OFFLINE_MODE` hanya mencakup otak (M0).
  - Sidecar aditif `memory_meta`/`memory_revisions` lewat
    `alfa.memory.schema.ensure_memory_schema()`; tidak ada `ALTER TABLE`
    pada tabel lama dan tidak dipanggil runtime (M1).
  - CLI `alfa memory status|backfill` dengan `--dry-run`, `--limit`,
    `--resume`, `--repair`, `--batch`, dan `--json`; backfill idempoten,
    hanya menulis sidecar, serta melaporkan integritas dan jumlah tabel
    lama sebelum/sesudah (M1).
  - `alfa.memory.ranker`: skor hybrid + recency + importance + usage +
    pinned, deduplikasi teks/Jaccard, MMR, dan budget token hard cap 1.5x
    (M2, murni tanpa DB).
  - `alfa.memory.api`: facade `recall`/`remember`/`forget`/`health` dan
    `shadow_compare`; recall read-only, `remember` menulis revisi hanya
    saat isi berubah, `forget` default arsip (M2; belum dipanggil runtime).
  - Integrasi runtime M3 di balik kill switch `ALFA_MEMORY_V2`:
    `turn_executor` memakai `RecallResult` saat `on`, tetap legacy saat
    `off`/`shadow`, dan menjadwalkan perbandingan shadow sebagai task latar
    dengan timeout 2,5 detik serta fallback legacy bila gagal.
  - `context_builder.build_memory_block(..., recall_result=...)` memakai
    item v2 dan melewati Auto-RAG ganda; `None` mempertahankan perilaku 7.0.
  - Refleksi memakai `remember(source="reflection")` saat `on`, tetap
    `save_memory_fact` saat `off`, dan meredaksi pola API key/token/private
    key sebelum menyimpan fakta.
  - Fakta `pinned` selalu masuk kandidat recall, termasuk saat query kosong,
    tanpa kebocoran lintas user.
  - Guard local-first M4: `strict` hanya memakai otak Ollama, melewati
    fallback kunci cloud dan rantai fallback Gemini, serta memberi error
    jelas bila otak lokal mati (tanpa fallback diam-diam).
  - Embedding M4: `ALFA_EMBED_BACKEND` (`auto` default), backend Ollama
    `/api/embed` bila `ALFA_OLLAMA_EMBED_MODEL` diisi, cache model
    fastembed/sentence-transformers per proses, dan `strict` tidak pernah
    memanggil Gemini atau mengunduh model saat runtime.
  - Ekstraksi graf `strict` melewati Gemini dan memakai regex fallback;
    mode `prefer` mencatat `local_first_cloud_fallback` tanpa isi teks.
  - CLI M5: `alfa memory recall <user> <query>` (`--limit`, `--tokens`,
    `--category`, `--include-archived`, `--json`) dan
    `alfa memory prune` (`--dry-run`, `--keep`, `--days`, `--json`).
    Prune manual menyimpan 20 revisi terbaru per `(user_id, key_topic)`
    dan 365 hari; tidak membuat skema baru bila sidecar belum ada.
  - `alfa doctor` M5 menampilkan mode local-first, mode Memory v2, backend
    embedding, status Ollama (reachable/unreachable/tidak dikonfigurasi),
    jumlah fakta/chunk/meta/revisi, dan batas cakupan strict tanpa secret.
  - Benchmark M5: fixture 40 query sintetis
    `tests/fixtures/memory_v2/mrr_queries.json` dan
    `scripts/bench_memory_v2.py`; MRR@5 v2 **0,9875** vs legacy 0,5000
    (+97,5%), p95 10k chunk **142,9 ms** pada host 4 vCPU.
- **7.0.0-alpha — Sovereign Runtime foundation (RFC-002)**:
  - `alfa.plugin_api` v1: manifest, health, state, context, protocol, error,
    dan validator; hanya bergantung pada stdlib.
  - Namespace `alfa.kernel` sebagai permukaan impor stabil untuk kontrak
    plugin, config, runtime context, permission, evidence, dan durable task.
  - Registry plugin + adapter legacy di balik `ALFA_KERNEL_PLUGINS=1`:
    discovery entry point `alfa.plugins`, lifecycle aman, stop berurutan
    terbalik dengan timeout, dan snapshot tanpa secret.
  - Event lifecycle plugin (`plugin_start`/`plugin_stop`/`plugin_failed`)
    tercatat di evidence ledger tanpa migrasi skema.
  - `alfa doctor` menampilkan jumlah plugin, API version, state, dan health.
  - Dokumentasi `docs/PLUGIN_API.md` + contoh `examples/plugins/hello/`.
  - Gate CI batas kernel (`scripts/check_kernel_boundary.py`) dan import
    budget `alfa.core`/`alfa.kernel`; lazy import menurunkan cold-start.
- **Hardening integrasi Rust `alfa_accel`** (`crates/alfa_accel/`, CI, Docker):
  - Gate CI baru `rust` menjalankan `cargo fmt --check`,
    `cargo clippy --all-targets -- -D warnings`, dan `cargo test --release`.
  - Dockerfile multi-stage membangun wheel Rust dengan Python 3.12 yang sama
    dengan runtime, lalu memasangnya di image akhir; `.dockerignore`
    mengecualikan `target/` dan `dist/`.
  - `scripts/setup.sh` membangun wheel secara opsional (opt-out
    `ALFA_SKIP_RUST=1`, gagal build tidak fatal); `docs/INSTALL.md` memuat
    prasyarat dan langkah Linux/macOS/Windows.
  - Benchmark reproducible `scripts/bench_rust_accel.py`: math **7,8–8,8×**,
    cosine batch JSON **6,1–6,4×**, cosine 1 pasang **3,5–3,6×**, BM25
    **2,7–2,9×**, FastPath **2,5–2,8×** (rentang beberapa run lokal; bukan
    jaminan universal).
  - Metadata packaging (`pyproject.toml` maturin, type stub `.pyi`,
    deskripsi/license/authors di `Cargo.toml`).
- **Perbaikan perilaku native**: GIL dilepas (`Python::detach`) pada fungsi
  CPU-bound (cosine, batch cosine, BM25) agar event loop tidak terblokir;
  `panic = "abort"` dihapus supaya panic Rust menjadi `PanicException`, bukan
  mematikan proses; `target-cpu=native` dihapus agar wheel portabel; telemetri
  hardware Rust hanya Linux dan mengembalikan `None` di OS lain sehingga
  `hardware_governor` fallback ke `psutil`.
- **Phase 7B harness infrastructure + 4 module coverage boost** (`tests/harness/`, `tests/test_phase7_*.py`):
  - 6 berkas harness baru: `TestApplication` (PTB), `FakeDiscordClient`,
    `DeterministicLLM` (RECORD/REPLAY/FAKE), `FakeTaskGroup`/`SequentialTaskGroup`.
  - 5 berkas tes baru untuk modul kritis: `telegram_bot.py` (42.59%),
    `discord_bot.py` (86.32%), `agentic.py` (70.59%), `documents.py` (71.05%),
    `parallel.py` (63.24%).
  - Overall coverage **80.05%** (34.691/43.334 statement) — target 80% tercapai.
  - Semua tes hermetik: SQLite sementara, `tmp_path`, mock HTTP/LLM/subprocess/GUI.
- **Phase 6 coverage hardening** (`tests/test_phase6_*.py`): 30 berkas tes
  hermetic baru untuk dashboard auth, callback menu, perintah WhatsApp,
  media player/AV, input automation, briefing, telecom, scraper, memory/vector,
  dan route dashboard. Overall coverage naik dari 67,84% (akhir Phase 5) ke
  **80,14%** (34.727/43.334 statement). `menus.py`, `wa.py`,
  `dashboard/routes/auth.py`, `media/player.py`, `media/av.py`,
  `input_automation.py`, dan `briefing.py` mencapai 100%. Semua tes memakai
  SQLite sementara/patch `ALFA_DB_PATH` serta mock HTTP/LLM/subprocess/GUI,
  tanpa menyentuh layanan produksi atau sesi WhatsApp.
- **Readiness probe + graceful shutdown** (`alfa/dashboard/health.py`,
  `alfa/dashboard/app.py`): `/readyz` dan `/api/readyz` memeriksa `SELECT 1`,
  jumlah tabel, direktori DB writable, serta melaporkan antrean dan turn chat
  aktif; DB/disk tidak sehat → HTTP 503. Saat shutdown, dashboard membatalkan
  scheduler, malloc-trim, seluruh turn chat aktif, lalu menutup pool SQLite.
  Unit systemd memakai `TimeoutStopSec=30`, compose `stop_grace_period: 30s`.
- **Request tracing & access log** (`alfa/dashboard/observability.py`): setiap
  response membawa `X-Request-ID` tervalidasi (anti log-injection); log memuat
  method, path tanpa query string, status, durasi, dan request-id, tanpa
  header sensitif.
- **Rate limit generasi chat** (`alfa/dashboard/ratelimit.py`): sliding window
  per IP, default 20 permintaan/60 detik (`ALFA_CHAT_RATE_LIMIT`,
  `ALFA_CHAT_RATE_WINDOW_SEC`, `0` = nonaktif) dengan `Retry-After` dan
  `X-RateLimit-*`.
- **Metrik operasional** (`/api/metrics`, `alfa/swarm/queue.py`): ukuran
  DB/WAL, statistik antrean swarm per status (`queue_stats`), dan jumlah turn
  chat aktif tanpa mengubah skema.
- **Retensi sesi dashboard** (`alfa/dashboard/routes/auth.py`): pembersihan
  sesi invalid/kedaluwarsa saat startup, default 30 hari
  (`ALFA_DASHBOARD_SESSION_RETENTION_DAYS`, `0` = nonaktif).
- **SBOM CycloneDX** (`scripts/generate_sbom.py`): dokumen 1.5 deterministik
  dari `requirements-lock.txt`, diunggah CI Code Quality sebagai artifact
  `sbom-cyclonedx`.
- **Dokumen operasi & privasi** (`docs/OPERATIONS.md`, `docs/PRIVACY.md`):
  runbook insiden, retensi data, dan inventaris data pihak ketiga.
- **Aksesibilitas dashboard**: skip-link ke konten utama, landmark
  `main#main-content`, `aria-live` pada riwayat chat, `:focus-visible`, dan
  dukungan `prefers-reduced-motion`.
- **Phase 5 coverage hardening** (`tests/test_phase5_*.py`): 144 tes hermetic
  untuk settings admin (redaksi rahasia, model per-key, update env), step
  executor swarm (planner/verifier/forced-JSON/scrape gate), loop proaktif
  (reminder, cron, digest, guardian, ambient, watchdog WA), registry situs,
  integrasi Google Sheets, dan smoke route dashboard. Lima modul kritis naik
  ke 85,9–91,2%; overall coverage 65,20% → **67,84%**. Semua tes memakai DB
  SQLite sementara dan tidak menyentuh layanan produksi/WhatsApp.

### Diperbaiki

- **Simpan agent tidak lagi menghapus tautan API key** (`static/js/app.js`):
  modal agent mengirim `api_key_id: null` ketika dropdown kunci belum dimuat
  atau tidak diubah, sehingga key yang sudah tertaut terhapus setiap kali agent
  disimpan. Pilihan key kini dipertahankan bila dropdown tidak disentuh, daftar
  agent di-refresh setelah simpan otak utama/hapus key, dan ganti key dalam
  provider yang sama tidak mereset model ke alias default yang tidak valid.
- **Fallback model saat genai mengembalikan error HTTP** (`alfa/bot/turn_executor.py`):
  loop kandidat model hanya menangkap `sqlite3.Error`/`RuntimeError`/`ValueError`/
  `TypeError`, sehingga `google.genai.errors.ClientError` (mis. 404 model
  `antigravity` di jalur Gemini) lolos dan mematikan seluruh rantai fallback —
  bot berhenti membalas tanpa pesan. Handler kini memakai `_TURN_EXEC_ERR`
  yang sudah menyertakan `genai.errors.APIError`; kandidat berikutnya tetap
  dicoba dan pesan error terakhir tetap dikirim bila semua gagal.
- **Pembacaan spreadsheet ID dari database** (`alfa/integrations/google_sheets.py`):
  query `system_settings` memakai `ORDER BY id` padahal tabel hanya punya
  `key`/`value`, sehingga konfigurasi dari dashboard selalu jatuh ke default.
  Kini memakai `ORDER BY rowid`; ID yang disetel lewat dashboard benar-benar
  terbaca.

- **Entrypoint bot di Docker Compose**: `command` kini memanggil
  `python3 -m alfa.bot.telegram_bot` (sebelumnya `bot.py` yang tidak ada).
- **Satu sumber versi**: OpenAPI, `/healthz`, `/api/metrics`, dan SBOM memakai
  `alfa.__version__`; tes tidak lagi mengunci versi hardcoded.

- **Chat workspace multi-thread ala Claude** (`alfa/core/db/conversations.py`,
  `alfa/dashboard/routes/chat.py`, `static/js/chat.js`, `templates/index.html`):
  tabel aditif `conversations` + kolom nullable `chat_history.conversation_id`
  dan `chat_history.metadata`. Dashboard kini punya panel riwayat dengan
  pencarian judul/isi, pin, rename, hapus, dan tombol percakapan baru. Setiap
  thread terisolasi: riwayat kanal Telegram/WhatsApp tetap memakai
  `conversation_id IS NULL`, sedangkan thread dashboard memakai jendela 40
  pesan tanpa kompaksi global. Mendukung edit pesan, regenerate balasan,
  ekspor per thread, dan hapus per thread.
- **Streaming token nyata di dashboard**: `POST /api/chat/stream` meneruskan
  token LLM (`streamer`), event `tool`, `start`, `progress`, `stopped`, dan
  `done` lewat SSE. Endpoint `POST /api/chat/stop` membatalkan giliran aktif;
  respons `done` membawa `conversation_id`, `request_id`, `user_message_id`,
  `message_id`, `tools_called`, dan metadata.
- **Headless approval gate** (`alfa/core/perm/gate.py`): gate non-interaktif
  untuk eksekusi dashboard-direct. Allowlist `tool_permissions`, capability
  grant, dan trust score operator tetap dihormati; tool HIGH/CRITICAL tanpa
  grant/trust jatuh ke kebijakan `NO_CHANNEL_POLICY` (default menolak). Tidak
  pernah menunggu prompt Telegram, sehingga streaming tidak tertahan.
- **Adapter Anthropic native** (`alfa/core/brain/anthropic_native.py`,
  `alfa/bot/pipeline/provider_adapter.py`): provider `anthropic`/`claude` kini
  memakai Messages API asli — `system` terpisah, konversi skema tool ke
  `input_schema`, loop `tool_use`/`tool_result`, streaming SSE, pencatatan
  token, dan fallback ke rantai Gemini bila gagal total. Jalur OpenAI-compatible
  untuk provider lain tidak berubah.
- **Routing model sadar kapabilitas** (`alfa/core/brain/model_router.py`,
  `alfa/bot/turn_executor.py`): kandidat model diurutkan berdasarkan kebutuhan
  `tools`/`vision`/`streaming` tanpa membuang model yang tidak cocok (hanya
  dipindah ke fallback terakhir). Tanpa kebutuhan kapabilitas, urutan lama
  dipertahankan persis.
- **Tool MCP dinamis** (`alfa/core/brain/mcp_bridge.py`,
  `mcp_list_tools`/`mcp_refresh_tools`): cache tool MCP berizin 0600, skema
  `mcp__<server>__<tool>` hanya disuntikkan bila
  `ALFA_MCP_DYNAMIC_TOOLS=true`, dan eksekusinya tetap melewati permission
  gate (nama dinamis = HIGH/fail-closed). Cache dibaca tanpa network saat
  giliran agent.
- **Coding worktree API** (`alfa/dashboard/routes/coding.py`): endpoint
  admin-only `GET/POST /api/coding/worktrees` serta merge/rollback eksplisit
  untuk sandbox `git_worktree_sandbox_*`. Mode coder di dashboard kini
  mengarahkan perubahan berisiko ke worktree terisolasi, tanpa auto-merge.
- **Backup DB terjadwal** (`scripts/backup_db.py` +
  `deploy/alfa-db-backup.service`/`.timer`): snapshot hot-safe harian pukul
  03:00 dengan verifikasi SHA-256 manifest, sidecar jumlah tabel/baris,
  pengecekan monoton terhadap DB sumber, retensi 7 snapshot harian + 4
  mingguan, dan sinkron offsite `rclone` yang fail-soft (kegagalan offsite
  tidak menggagalkan backup lokal). Perintah `verify <archive>` dan
  `restore-drill` menguji arsip ke DB sementara tanpa menyentuh produksi.
- **Isolasi backup test**: `tests/conftest.py` mengarahkan `ALFA_BACKUP_DIR`
  ke direktori sementara, sehingga test tidak lagi menulis snapshot DB test ke
  `~/.alfa/backups` produksi. `tests/test_backup_ops.py` mengunci perilaku
  snapshot, sidecar, drill, kegagalan sumber, dan isolasi direktori.

### Diperbaiki

- **Wipe global chat ikut membersihkan thread**: `clear_user_chat_history`
  tanpa `conversation_id` kini menghapus baris `conversations` milik user,
  sehingga tidak menyisakan thread kosong setelah riwayat dibersihkan.
  Penghapusan berlingkup (`conversation_id` diisi) tetap mempertahankan
  metadata thread.
- Inspeksi backup memuat ekstensi `sqlite_vss` bila tersedia dan mencatat
  tabel virtual yang tidak dapat dihitung sebagai `skipped`, bukan gagal
  seluruh backup.
- **Sesi orphan tidak lagi otomatis admin**: `validate_session` hanya
  mengizinkan `user_id=0` bila token bertanda `admin_local` yang ditandatangani
  server; user yang tidak ada atau nonaktif ditolak.
- **Fallback Rust benar-benar graceful**: `NameError`/`ImportError` saat modul
  `alfa_accel`, `camoufox`, atau ekstra stealth `scrapling` tidak tersedia kini
  ditangkap dan dialihkan ke implementasi Python/error terstruktur, bukan
  menggagalkan tool.
- **CI**: build Rust memakai `maturin build` + wheel (bukan `maturin develop`
  yang butuh venv), type-check memasang `google-genai`/`mcp`, dan kapabilitas
  ArtCraft tetap lengkap saat `flatpak` tidak tersedia.
- **CI Dependency Check deterministik**: `scripts/check_dependency_audit.py`
  memindai `requirements-lock.txt` (bukan seluruh environment runner) dan
  hanya menggagalkan job bila advisory punya versi perbaikan; advisory tanpa
  fix tetap dicatat sebagai warning. Artifact `safety-report.json` kini JSON
  bersih dan selalu diunggah, termasuk saat job gagal.

### Keamanan

- **Cleanup residu dashboard**: 946 akun non-operator dihapus (947 → 1 user,
  832 → 1 admin), seluruh sesi lama di-invalidasi, dan 183 kunci 9router tidak
  aktif dihapus (190 → 7 kunci). Backup terverifikasi dibuat sebelum cleanup;
  manifest tersimpan di `~/.alfa/quarantine/`.
- **Backup offsite terenkripsi**: remote `gdrive1-alfa-crypt:` (rclone crypt)
  menggantikan salinan plaintext; salinan plaintext lama di Drive sudah
  dihapus. Kunci recovery disimpan di `~/.config/alfa/secrets.env`
  (`ALFA_BACKUP_CRYPT_PASSWORD`), tidak di repo.

## [2.20.0] — 2026-11-16

Rilis P1/P2 **Durable, Reusable & Trustworthy**: giliran agent kini punya
checkpoint yang bisa dipulihkan, trajectory sukses bisa dikompilasi menjadi
workflow reusable, izin tool punya grant berlingkup/time-bound, dan Trust
Center menampilkan seluruh jejak tersebut di dashboard. Semua fitur aditif,
ber-feature-flag, dan default `shadow` agar perilaku lama tidak berubah.

### Ditambahkan

- **Durable Task Runtime** (`alfa/core/db/durable_tasks.py`): tabel SQLite
  aditif `durable_tasks` menyimpan status setiap giliran (`running`,
  `completed`, `failed`, `interrupted`, `paused`), prompt, model, langkah tool
  terakhir, attempt, dan error. `run_agent_turn` mencatat checkpoint per
  putaran tool dan menutup status di `finally`; startup bot/dashboard
  menandai tugas `running` yang basi sebagai `interrupted` (tanpa menjalankan
  ulang). Resume **eksplisit** via `/lanjut <task_id>` hanya aktif pada mode
  `ALFA_DURABLE_TASKS=on`; `/runs` menampilkan riwayat. Retensi default 30
  hari / 5.000 baris (`ALFA_DURABLE_RETENTION_DAYS`, `ALFA_DURABLE_MAX_ROWS`).
- **Skill Compiler** (`alfa/core/brain/skill_compiler.py`): mengompilasi
  urutan tool dari `agent_trajectories` yang sukses (minimal 2 tool, support
  default 2) menjadi workflow terstruktur di tabel aditif
  `alfa_compiled_skills`. Mode `ALFA_SKILL_COMPILER`: `off`/`shadow` (default,
  tersimpan **inactive**)/`on` (aktif + blok workflow disuntikkan ke prompt
  bila relevan). Perintah `/skills compile` menjalankan kompilasi idempoten;
  `ALFA_SKILL_COMPILER_MIN_SUPPORT`/`LOOKBACK_DAYS`/`PROMPT` mengatur ambang
  dan injeksi.
- **Capability Security** (`alfa/core/perm/capabilities.py`): tabel aditif
  `capability_grants` menyimpan grant per chat/tool dengan `expires_at`,
  `max_uses`, scope, dan audit `uses`. Layer ini duduk di atas permission gate:
  mode `off`/`shadow` (default, hanya mencatat)/`on` (grant valid
  auto-approve, sekali pakai berkurang atomik). `ALFA_CAPABILITY_REQUIRED=true`
  membuat tool HIGH/CRITICAL tanpa grant ditolak (fail-closed). Pada mode
  `on`, tombol "Izinkan Selalu" menjadi grant berbatas waktu, bukan izin
  permanen. Perintah `/capability [status|grant|revoke]`; Trust API
  read-only tersedia di `/api/v1/trust/capabilities`.
- **Trust Center UI** (`templates/index.html`, `static/js/modules/trust_center.js`):
  panel read-only di dalam tab Guardian menampilkan ringkasan evidence,
  status per tool, context governor, capability grant, durable task, workflow
  terkompilasi, dan 50 evidence terbaru. Memuat otomatis saat tab Guardian
  dibuka; tanpa `<button>` baru agar snapshot Playwright tetap identik.
  Endpoint read-only baru: `GET /api/v1/trust/capabilities`, `/tasks`,
  `/skills`.
- **Konfigurasi**: variabel `.env.example` untuk `ALFA_DURABLE_*`,
  `ALFA_SKILL_COMPILER_*`, dan `ALFA_CAPABILITY_*`, semuanya default `shadow`
  atau nilai aman.

### Kualitas

- Tes baru: `tests/test_durable_tasks.py` (8),
  `tests/test_skill_compiler.py` (6),
  `tests/test_capability_security.py` (7), plus 4 tes Trust API/SPA baru di
  `tests/test_trust_api.py`.
- Total test: **1.975 → 2.000**; coverage `alfa/`: **64,93% → 64,95%**.
- `ruff` bersih, `mypy` 0 issue di **347 file**, `bandit -ll` 0 Medium/High,
  budget TRY/BLE tetap **510**, 0 `except Exception: pass`.
- Playwright snapshot 375/768/1024/1440 tetap lolos tanpa regenerasi baseline.
- Default aman: seluruh fitur baru berjalan `shadow`; aktifkan `on` setelah
  observasi di Trust Center.

## [2.19.0] — 2026-11-14

Rilis P0 **Trustworthy & Efficient**: setiap eksekusi tool yang menyentuh
artefak kini punya bukti deterministik (path + SHA-256), edit Excel punya
preview/undo, dan konteks percakapan dijaga oleh governor biaya — semuanya
aditif, ber-feature-flag, dan default `shadow` agar tidak mengubah perilaku.

### Ditambahkan

- **Evidence Ledger** (`alfa/core/db/evidence.py`): tabel SQLite aditif
  `evidence_ledger` mencatat `turn_id`, chat, tool, status
  (`success`/`preview`/`error`), path artefak nyata, SHA-256 + ukuran file,
  cuplikan output teredaksi, dan metadata. Hanya tool yang menyentuh
  artefak/mutasi yang dicatat agar ledger tidak membengkak oleh tool baca.
  Retensi default 90 hari / 100.000 baris dengan prune oportunistik tiap 100
  tulisan (`ALFA_EVIDENCE_RETENTION_DAYS`, `ALFA_EVIDENCE_MAX_ROWS`). Selalu
  fail-soft dan tidak pernah mengganggu jalur tool.
- **Turn ID per giliran** (`alfa/core/runtime_ctx.py`,
  `alfa/bot/turn_executor.py`): setiap giliran mendapat `turn_id` unik yang
  mengikat tool call, bukti, dan balasan. Mode `ALFA_EVIDENCE_LEDGER`:
  `off`/`shadow` (default, hanya log) / `on` (menambahkan blok
  "Bukti eksekusi" yang idempoten ke balasan).
- **Excel dry-run + undo** (`alfa/tools/media/documents.py`):
  `update_excel_sheet` menerima `dry_run=True` untuk diff deterministik
  (aksi sheet, header sebelum/sesudah, jumlah baris, sampel, SHA-256 file;
  tidak menulis apa pun) dan `keep_backup=True` untuk menyimpan `.bak-*`
  beserta `backup_path`/`undo_hint`. Tool baru `restore_excel_backup`
  memulihkan dari backup yang dijaga ketat (harus `.bak-*` di folder yang
  sama), menyalin safety file lebih dulu, dan memverifikasi workbook hasil
  restore. Risk tier `MEDIUM`.
- **Context & Cost Governor** (`alfa/core/brain/context_governor.py`):
  perluasan `_compact_convo` dengan mode `ALFA_CONTEXT_GOVERNOR` =
  `off`/`shadow`/`on` (default `shadow`). Mode `on` menambahkan kompaksi
  head+tail adaptif, hard budget (`ALFA_CONTEXT_HARD_BUDGET`), dan
  pemangkasan output tool baru sebelum masuk riwayat. Statistik karakter
  dihemat, estimasi token, dan jumlah pesan tool diekspos untuk observability.
- **Trust API read-only** (`alfa/dashboard/routes/trust.py`):
  `GET /api/v1/trust/summary`, `/evidence`, `/evidence/{turn_id}`, dan
  `/context` untuk panel Trust Center (bukti terbaru, ringkasan status/tool,
  statistik governor).
- **Panduan prompt**: `update_excel_sheet` menyarankan `dry_run` sebelum
  menulis dan `keep_backup` bila perubahan perlu di-undo; tool baru terdaftar
  di domain `office` dan dipilih Tool-RAG untuk permintaan undo/restore.

### Kualitas

- Tes baru: `tests/test_evidence_ledger.py` (13),
  `tests/test_context_governor.py` (8), `tests/test_trust_api.py` (4), plus
  7 tes dry-run/backup/restore di `tests/test_update_excel_sheet.py`.
- Total test: **1.943 → 1.975**; coverage `alfa/`: **64,62% → 64,93%**.
- `ruff` bersih, `mypy` 0 issue di **342 file**, `bandit -ll` 0 Medium/High,
  budget TRY/BLE tetap **510**, 0 `except Exception: pass`.
- Default aman: evidence ledger & governor berjalan `shadow` (tidak mengubah
  balasan/perilaku); aktifkan `on` setelah observasi.

## [2.18.0] — 2026-11-14

Rilis kepercayaan lanjutan: **edit Excel deterministik dengan verifikasi
read-back** dan **grounding atribusi tool** — agen tidak lagi bisa mengklaim
`OCR tesseract` (atau tool/library lain) yang tidak benar-benar dieksekusi pada
giliran tersebut.

### Ditambahkan

- **Tool `update_excel_sheet`** (`alfa/tools/media/documents.py`): menambah
  atau mengganti sheet di workbook `.xlsx/.xlsm` yang sudah ada, dengan mode
  `upsert`, `replace`, dan `append`; header/rows menerima list atau JSON;
  styling header, freeze panes, dan auto-width. Penulisan bersifat atomik
  (temp file + `os.replace`), membuat backup otomatis, dan **membuka ulang
  workbook** untuk memverifikasi sheet, header, serta jumlah baris sebelum
  melaporkan sukses. Bila verifikasi gagal, file asli dipulihkan. Tool
  terdaftar di domain `office` dengan risk tier `MEDIUM`.
- **Guard grounding atribusi** (`alfa/core/brain/claim_grounding.py`):
  memeriksa klaim library yang dikurasi (tesseract/pytesseract, whisper,
  ffmpeg, playwright, openpyxl, pandas, libreoffice, dll.) dan nama tool yang
  ditulis dalam backtick terhadap catatan eksekusi turn. Hanya konteks klaim
  yang ditandai; negasi, kalimat kondisional, dan fenced code block diabaikan.
  Peringatan `Catatan atribusi` mencantumkan tool yang benar-benar tercatat,
  bersifat idempoten, dan fail-safe.
- **Prompt hardening**: aturan atribusi tool di `HONESTY_BLOCK` dan panduan
  penggunaan `update_excel_sheet` (bukan `execute_bash_command`) di
  `TOOL_FIRST_EXECUTION_BLOCK`.

### Kualitas

- `tests/test_update_excel_sheet.py` (9 tes) mencakup create, upsert,
  append, replace, dict rows, input invalid, file korup, dan restore saat
  verifikasi gagal; `tests/test_claim_grounding.py` (13 tes) mencakup klaim
  palsu, grounded via argumen bash, negasi/kondisional, code block, tool
  backtick, deduplikasi, idempotensi, dan fail-safe; 2 tes integrasi baru di
  `tests/test_turn_executor.py`.
- Total test: **1.919 → 1.943**; coverage `alfa/`: **64,4% → 64,62%**.
- `ruff` bersih, `mypy` 0 issue di 339 file, `bandit -ll` 0 Medium/High,
  budget TRY/BLE tetap **510**, 0 `except Exception: pass`.

## [2.17.0] — 2026-11-12

Rilis kepercayaan: **klaim "file sudah diperbarui" kini diverifikasi**, dua
giliran tidak lagi berjalan tumpang tindih, dan audit trail menyimpan argumen
tool (teredaksi).

### Perbaikan

- **Guard verifikasi artefak** (`alfa/core/brain/artifact_verify.py`):
  sebelum balasan dikirim, klaim mutasi file diverifikasi secara deterministik
  — file harus ada, `mtime` harus berada di dalam jendela giliran, dan sheet
  Excel yang diklaim harus benar-benar ada. Jika tidak terbukti, balasan diberi
  peringatan tegas. Guard fail-safe (error verifikasi tidak mematikan turn) dan
  idempoten (aman dipanggil di dua lapisan).
- **Serialisasi giliran per chat** (`alfa/bot/turn_executor.py`): lock per
  `chat_id` mencegah dua turn (mis. dua foto berurutan) menulis/membalas
  bersamaan. Lock dipisah per event loop agar aman di tes.
- **Audit trail argumen tool** (`alfa/core/runtime_ctx.py`, `agentic.py`,
  `tool_exec.py`, `turn_executor.py`): `agent_trajectories.tool_calls_json`
  kini menyimpan `{"tool": ..., "args": ...}` dengan redaksi rahasia dan
  pemotongan 400 karakter. Jalur Gemini dan OpenAI-compatible sama-sama
  tercatat.
- **Guard lapis kedua** (`alfa/bot/handlers/common.py`): peringatan verifikasi
  tetap dipertahankan bila audit learning-loop mengganti teks balasan.

### Kualitas

- `tests/test_artifact_verify.py` (10 tes), `tests/test_runtime_ctx.py` (5 tes),
  3 tes baru di `tests/test_turn_executor.py`, plus asersi audit args di
  `tests/test_cloud_menu_and_agentic.py`.
- Total test: **1.901 → 1.919**; coverage `alfa/`: **64,3% → 64,4%**.
- `artifact_verify.py` 88,8%; `runtime_ctx.py` 94,9%; `turn_executor.py` 96,4%.
- `ruff` bersih, `mypy` 0 issue di 338 file, `bandit -ll` 0 Medium/High,
  budget TRY/BLE tetap **510**, 0 `except Exception: pass`.

## [2.16.0] — 2026-11-12

Rilis kualitas: **dokumen lapangan telecom 92% teruji** — alur bisnis inti
(Surat Jalan/DO, voice note mandor, inspeksi foto) yang sebelumnya 37%.

- **`tests/test_telecom_documents.py` (24 tes baru, hermetik)**:
  - transkripsi voice note: kunci Gemini, JSON ber-fence, JSON rusak, fallback
    faster-whisper lokal, error berlapis;
  - ekstraksi entitas fallback lokal (kabel meter, tiang, FDT/FAT, kendala);
  - Delivery Order: PDF teks digital (nomor/tanggal/tujuan/item), PDF rusak,
    OCR vision gambar, tanpa kunci, JSON vision rusak, pencocokan BOQ
    (`SUFFICIENT`/`PARTIAL`/`EXTRA`);
  - inspeksi surat jalan: berkas hilang, ekstensi tak didukung, berkas tak
    terbaca, vision sukses, fallback heuristik, input PDF via fitz.
- Coverage `alfa/tools/telecom_tools/documents.py`: **37% → 91,8%**.
- Total coverage repo: **63,9% → 64,3%**; total test **1.877 → 1.901**.

## [2.15.0] — 2026-11-12

Rilis perbaikan + kualitas: **router pesan utama 94% teruji** dan satu kelas
bug "pengguna tidak dibalas saat SQLite gagal" dibereskan.

### Perbaikan

- **Balasan tidak lagi hilang saat penyimpanan riwayat gagal**
  (`alfa/bot/handlers/messages.py`): jalur sapaan instan, Apex fast-path, dan
  sapaan hasil transkripsi voice memakai `except _HANDLER_ERR` yang **tidak**
  mencakup `sqlite3.Error`. Saat DB terkunci/korup, exception lolos dan
  pengguna tidak menerima balasan sama sekali. Kini memakai `_MSG_DB_ERR`
  (mencakup `sqlite3.Error`) sehingga balasan tetap terkirim.

### Tes

- **`tests/test_handlers_messages_flows.py` (37 tes baru, hermetik)**:
  batching pesan terusan (debounce, merge, pemakaian sekali, kedaluwarsa),
  kartu rekap Lahat/Curup & briefing (sukses/gagal), pintasan menu/hub/status,
  learning loop (koreksi, reinforcement, error ditelan), Apex fast-path,
  reset kuota, mode SWARM (sukses, pendek→single, cancelled, gagal, cancel
  paksa), kegagalan turn tunggal, fallback typing/streamer, mode balasan suara
  (TTS, error, pembersihan berkas), dan seluruh jalur voice note
  (transkripsi sukses/gagal/greeting/generic).
- Coverage `alfa/bot/handlers/messages.py`: **50,3% → 94,2%**.
- Total coverage repo: **63,4% → 63,9%**; total test **1.840 → 1.877**.

## [2.14.0] — 2026-11-12

Rilis kualitas: **mesin giliran agent (`bot/turn_executor.py`) kini 96% teruji**
(sebelumnya 50,7%) — jalur yang dilalui SETIAP pesan pengguna.

- **`tests/test_turn_executor.py` (33 tes baru, hermetik)**: kunci API hilang,
  provider non-Gemini + fallback-nya, fast-path konversi berkas (0 token),
  pemangkasan riwayat panjang, kegagalan compaction, tool loop (eksekusi,
  penolakan gate, gate error fail-closed, tanpa gate, paralel, timeout,
  exception tool jadi payload error), streaming + fallback, wrap-up saat model
  bisu, fallback kunci vault, penandaan circuit breaker 429, dan telemetri
  wrapper `run_agent_turn`.
- Coverage `alfa/bot/turn_executor.py`: **50,7% → 96,1%**.
- Total coverage repo: **63,1% → 63,4%**; total test **1.807 → 1.840**.

## [2.13.0] — 2026-11-12

Rilis perbaikan: **dua bug produksi pada aksi dokumen 1-klik** diperbaiki dan
dikunci dengan tes, plus jalur pemulihan dokumen yang kini tahan DB rusak.

### Perbaikan

- **Tombol "Buat Excel" tidak pernah berfungsi** (`alfa/bot/handlers/documents.py`):
  kode mengimpor `alfa.tools.data.office_suite` yang **tidak ada** (modul nyata:
  `alfa.tools.media.documents`), dan memakai parameter `headers_json` padahal
  fungsi aslinya menerima `headers`. Setiap penekanan tombol jatuh ke jalur
  error. Kini memakai modul & parameter yang benar.
- **Impor builder gagal tidak lagi mematikan callback**: `ImportError`
  ditambahkan ke `_DOC_FAST_ERR`, sehingga kegagalan fast-path selalu jatuh ke
  jalur LLM (degradasi anggun) alih-alih melempar ke router.
- **Pemulihan dokumen tahan DB hilang/rusak**: `_get_or_recover_recent_doc`
  kini menangkap `sqlite3.Error`; sebelumnya DB baru/korup membuat handler
  melempar `OperationalError` alih-alih mengembalikan `None`.

### Tes

- **`tests/test_handlers_documents.py` (27 tes baru, hermetik)**: cache
  RAM/disk/SQLite (termasuk penanda batch), parser ringkasan→tabel, aksi
  `docact:*` (PDF & Excel instan 0-token, fallback LLM, pembersihan sandbox,
  prompt batch, pemotongan konteks panjang), eksekutor batch (satu/banyak
  dokumen, multimodal, kegagalan LLM).
- Coverage `alfa/bot/handlers/documents.py`: **41,5% → 71,1%**.
- Total coverage repo: **62,9% → 63,1%**; total test **1.780 → 1.807**.

## [2.12.0] — 2026-11-12

Rilis kualitas: **UI cloud (Sheets/Drive) kini 100% teruji** — permukaan yang
paling sering dipakai operator dan sebelumnya hanya 39% coverage.

- **`tests/test_cloud_menu_render.py` (54 tes baru, hermetik)**:
  - helper & format (ikon semua tipe, truncation, cache sticky/TTL),
  - render Cloud Hub, Sheets (home/tab/semua/selection), Drive
    (home/cloud files/detail), mount lokal (files/detail/paginasi),
  - `_edit_or_send` untuk 4 jalur (edit sukses, "not modified", `RetryAfter`,
    error tak terduga → fallback kirim),
  - router `cx|*` (auth ditolak, semua domain, `set` sheet, error render
    tertangkap & tidak dilempar), slash command `/sheets` `/drive` `/cloud`.
- Coverage `alfa/bot/cloud_menu.py`: **39% → 100%**.
- Total coverage repo: **61,9% → 62,9%**; total test **1.726 → 1.780**.

## [2.11.0] — 2026-11-12

Rilis struktur: **monolit terakhir** (`alfa/swarm/engine.py`, 1.327 baris) dipecah
menjadi paket tanpa merusak kontrak patch.

- **`alfa/swarm/engine.py` → paket `alfa/swarm/engine/`** (`_state`, `modes`,
  `tracing`, `parallel`, `orchestrator`).
- **Kontrak patch test tetap utuh.** 26 nama yang dipatch di test
  (`_cancel_requested`, `_execute_agent_step`, `_CHECKPOINT_AVAILABLE`,
  `_SwarmCheckpoint`, `log_live`, `_MISSION_START`, ...) kini dibaca lewat
  accessor/wrapper yang selalu meneruskan ke paket `alfa.swarm.engine`, sehingga
  `patch("alfa.swarm.engine.X")` tetap memengaruhi pemanggil internal.
  (Catatan: PEP 562 `__getattr__` ternyata **tidak** berlaku untuk lookup
  global di dalam fungsi — dipakai wrapper eksplisit.)
- **Tidak ada file >1.000 baris lagi** di `alfa/`; yang terbesar sekarang
  `tools/telecom_tools/whatsapp.py` (996 baris).
- Coverage `bot/handlers/messages.py` 39% -> 50%, `core/brain/agentic.py`
  40% -> 70%, `tools/filesystem/universal_file_extractor.py` 46% -> 61%,
  `tools/media/documents.py` 52% -> 62% (total 61,9%).

## [2.10.0] — 2026-11-12

Rilis struktur & coverage: dua monolit terakhir dipecah, jalur pesan utama bot
kini terlindungi test.

- **`alfa/memory/graph_rag.py` (1.298 baris) → paket 9 modul** — `_db`, `_llm`,
  `extract`, `query`, `communities`, `context`, `consolidation`, `export`.
- **`alfa/core/apex/software_factory.py` (1.090 baris) → paket 6 modul** —
  `_heal`, `_db`, `_audit`, `_verify`, `_build`. Import path publik tetap.
- **File >1.000 baris tersisa hanya 1**: `alfa/swarm/engine.py` (1.327) yang
  **sengaja** tidak dipecah (namespace modulnya = kontrak 25 titik patch di test).
- **Coverage jalur pesan utama bot**: `bot/handlers/messages.py` 39% → **50%**
  lewat `tests/test_handlers_messages.py` (fast-path WA, sapaan instan, kartu
  rekap + catatan basi, pesan normal via agent turn, voice note gagal).
  Coverage total 61,2% → **61,4%**.
- Test mock yang menyamar jadi benar: patch diarahkan ke atribut paket yang
  dipakai lapisan `_compat` (`_is_authorized`, `_run_agent_turn`) — sebelumnya
  test bisa hijau tanpa benar-benar menguji jalur yang dimaksud.

## [2.9.0] — 2026-11-12

Rilis kualitas: utang exception dipersempit per-konteks di seluruh lapisan.

- **Blind `except Exception`: 670 → 101** (budget lint TRY/BLE **988 → 505**).
  Narrowing dilakukan per-konteks (berkas/JSON, SQLite, HTTP/httpx/requests,
  Google API, Telegram, subprocess, LLM) — 5 batch, masing-masing diverifikasi
  dengan seluruh test suite.
- **Sisa 101 handler** sengaja dibiarkan lebar: jalur LLM, browser/Playwright,
  GUI/display, dan SDK yang bisa raise apa pun. Semuanya kini punya alasan
  eksplisit (`# noqa: BLE001 - ...`) dan **beku** oleh gate `lint_budget.py`.
- **Mock test yang tidak realistis diperbaiki**: `Exception` generik →
  `telegram.error.TimedOut`, `httpx.ConnectError`, `urllib.error.HTTPError`,
  `ConnectionError` — test kini mensimulasikan kegagalan yang benar-benar
  terjadi di produksi.
- **Error contract video seragam**: kegagalan ffmpeg mengembalikan dict error.

## [2.8.0] — 2026-11-11

Rilis kedua overhaul: jembatan WhatsApp dipulihkan, monolit dipecah, utang
exception dibersihkan, dan jalur berisiko diberi tes.

- **Jembatan WhatsApp dipulihkan** (detail di entri "Fase 4" di bawah) —
  bot WA kembali `READY` tanpa scan QR; rekap material kembali memakai data
  live (`/api/chats?limit=200`) dan menandai data basi secara eksplisit.
- **Monolit dipecah**: `alfa/bot/advanced_commands.py` (1.464 baris) →
  paket `_common`/`_compat`/`wa`/`sites`/`commands`; import path publik tetap.
  `alfa/swarm/engine.py` **sengaja tidak** dipecah: namespace modulnya adalah
  kontrak yang dipakai 25 titik patch di test (`_cancel_requested`,
  `_execute_agent_step`, `_CHECKPOINT_AVAILABLE`, dll).
- **Utang exception**: budget TRY/BLE turun **988 → 629**; 353 blind catch
  dipersempit ke tuple tipe konkret (DB/subprocess/HTTP/JSON/import/indexing).
  Modul dengan SDK heterogen (playwright/httpx/LLM/telegram) sengaja
  dibiarkan — dan dibekukan agar tidak tumbuh lagi.
- **Tes jalur berisiko**: `tests/test_risky_paths.py` (web search, orkestrator
  video, parser payload video) — coverage orkestrator video 12% → 63%,
  total coverage 60,8% → **61,1%**.
- **Error contract video seragam**: kegagalan ffmpeg kini mengembalikan dict
  error (sebelumnya melempar RuntimeError ke pemanggil).

## [2.7.0] — 2026-11-11

Rilis overhaul: keamanan runtime diperketat, secret dipindah keluar repo,
tiga monolit dipecah, dan gate baru mencegah regresi.

Ringkasan (detail per fase di bawah):
- **Keamanan**: canary tanpa `exec()` in-process, permission gate fail-closed,
  boot guard whitelist, secret privat di `~/.config/alfa/secrets.env`,
  Bandit 0 Medium/High, 0 handler exception senyap.
- **Struktur**: `telecom_tools` (3.537 baris), `system/integrations` (1.073),
  dan `bot/handlers` (2.839) dipecah menjadi paket — import path publik
  tidak berubah.
- **Kualitas**: 1.664 test, coverage 60,82%, 6 E2E test lintas-lapis,
  schema tool disatukan + anotasi string diresolusi (35 parameter).

### Fase 4 — persempit blind except Exception di modul kritis (2026-11-11)
- **Bridge WhatsApp dipulihkan (insiden 6 Nov 2026).** Akar masalah ada di
  repo `wa-sheets-bot`: (1) WhatsApp Web memblokir Chrome **headless**
  (halaman "browser tidak didukung") → klien macet di `INITIALIZING`,
  watchdog autoRecover tiap 5 menit, API live 503; (2) race di
  `whatsapp-web.js` — event `ready` hanya terbit saat transisi
  `change:hasSynced`, yang sudah lewat bila sesi ter-sinkron lebih dulu.
  Perbaikan: mode headful (Xvfb) + `nudgeReadyIfAlreadySynced()`. Sesi
  **tidak** dihapus/di-reset — bot kembali `READY` tanpa scan QR.
- **Sisi ALFA**: rekap material kini meminta daftar chat lengkap
  (`/api/chats?limit=200`); default bot hanya 15 chat teratas sehingga grup
  material (lahat/curup/lampung) di luar viewport dan data basi terpakai.
- **Guard kesegaran data** (lihat entri di bawah) kini melaporkan
  `bridge_ready=True` + sumber live setelah perbaikan.
- **Guard kesegaran data rekap WhatsApp.** `reconcile_whatsapp_material_group`
  kini menghitung `data_freshness` (live/arsip, umur pesan terakhir, status
  bridge) dan **menandai rekap basi** (>24 jam) dengan peringatan eksplisit —
  di respons tool maupun di kartu Telegram. Sebelumnya rekap dari arsip
  11 hari lalu tetap terlihat "mutakhir".
  ⚠️ Insiden TERAMATI (bukan caused by overhaul): jembatan `wa-sheets-bot`
  tidak pernah mencapai status READY sejak **6 Nov 2026**; watchdog
  `autoRecover` berputar tiap 5 menit (`clearSession: false` — sesi tidak
  dihapus) dan API live membalas 503. Perbaikannya ada di repo
  `wa-sheets-bot` (versi `whatsapp-web.js` vs WhatsApp Web saat ini).
- **Blind `except Exception` di modul kritis dipersempit** ke tuple error
  spesifik per konteks (Telegram API, SQLite, subprocess, HTTP LLM, import):
  `core/perm/gate.py`, `core/brain/{tool_exec,agentic,learning_loop}.py`,
  `core/apex/{canary_evolution,software_factory,computer_use}.py`,
  `core/db/{connection,tasks}.py`, `core/{metrics,notification,token_usage}.py`,
  `swarm/{engine,llm_client,step_executor}.py`,
  `tools/system/{execution,integrations/whatsapp}.py`.
  Handler yang **wajib** luas (kode tool arbitrer, SDK LLM) diberi alasan
  eksplisit, bukan dihapus.
- **Budget lint TRY/BLE turun 988 → 899 instans** (dibekukan lewat
  `scripts/lint_budget.py --apply`).
- **Bug pollusi test yang sudah ada sebelumnya diperbaiki:**
  `tests/test_security.py` meninggalkan entri `_PENDING` basi sehingga
  `tests/test_critical_paths.py` gagal bila urutan file dibalik. Suite kini
  tidak bergantung urutan.
- **Rilis v2.7.0** (versi aplikasi 2.6.0 → 2.7.0) + tag `v2.7.0` di-push.

### Fase 3 overhaul — guard whitelist, config pack, gate exception senyap (2026-11-11)
- **Boot guard: unrestricted wajib punya whitelist spesifik.**
  `ALFA_UNRESTRICTED=true` dengan `ALLOWED_USER_IDS` kosong/wildcard kini
  DITOLAK saat start (sebelumnya hanya peringatan) — tanpa whitelist, siapa
  pun yang bisa menghubungi bot dapat menjalankan tool di host. Guard juga
  memuat env efektif dulu (`ensure_env_loaded`) agar whitelist tidak
  terbaca kosong karena urutan import.
- **Config pack** (`alfa/config/packs/`): data domain (cluster, constraint
  simbolik, peta mandor) kini dapat dipaketkan per wilayah/tenant lewat
  `ALFA_CONFIG_PACK`; pack bawaan `default` (produksi) & `demo` (sintetis).
  Pack tak dikenal → fallback ke `default` + peringatan.
- **Gate CI baru:** `scripts/check_silent_exceptions.py` melarang
  `except Exception: pass` (6 handler di `plugins/` ikut diperbaiki).
- **Backup `.env` pindah keluar repo** (`~/.config/alfa/env-backup-*.bak`).
- **Budget lint turun** 988 → 986 instans (pesan guard dipindah ke konstanta).
- **Bandit kembali 0 Medium/High**: cache unggahan dokumen dipindah ke folder
  privat per-user (`/tmp/alfa_uploads_<uid>`, mode 0700, bukan `/tmp` global),
  dan 10 temuan Medium diberi anotasi `# nosec` *berserta alasannya*
  (query placeholder-`?`, `urlopen` localhost, `exec` opt-in).

### Fase 2 overhaul — secret keluar repo, monolit dipecah, E2E test (2026-11-10)
- **Secret privat benar-benar dipindah.** 30 kunci dari `.env` repo
  dipindahkan ke `~/.config/alfa/secrets.env` (mode 600) lewat
  `scripts/migrate_secrets.py --apply --strip` (backup `.env.bak-<ts>`
  tersimpan). Dashboard, CLI, dan permission auditor kini memakai
  resolusi sumber env tunggal (`env_file_paths()` / `active_env_path()`),
  jadi UI settings tetap menulis ke file yang benar.
- **`alfa/bot/handlers.py` (2.839 baris) → paket `alfa/bot/handlers/`**
  (`_state`, `_compat`, `common`, `artifacts`, `documents`, `forwards`,
  `menus`, `messages`, `media`). Import path publik tetap; lapisan
  `_compat` menjaga patch/mock pada `alfa.bot.handlers.<nama>` tetap
  memengaruhi pemanggil internal.
- **131 `except Exception: pass` senyap dihentikan** — kini mencatat log
  debug tanpa mengubah alur kontrol (cleanup browser, shutdown executor,
  ingesti arsip, dan berbagai jalur best-effort).
- **E2E test hermetik** (`tests/test_e2e_flows.py`): Telegram (sapaan →
  balasan + riwayat DB; pertanyaan → agent turn → balasan), WhatsApp
  (HTTP server lokal menyamar sebagai bot wa-sheets-bot), Dashboard
  (`/api/settings` tanpa bocor nilai mentah, `/health` status DB).
- **15 commit bersih** + working tree kembali bersih (72 file sebelumnya
  menumpuk).

### Security hardening — canary subprocess, secrets di luar repo, domain config (2026-11-10)
- **Canary Gate tidak lagi `exec()` di proses utama.** Verifikasi hanya
  parse + compile; smoke test berjalan di subprocess dengan timeout, rlimit,
  cwd sementara, dan environment minimal. Hot-load dinonaktifkan secara
  default dan hanya aktif dengan `ALFA_ALLOW_DYNAMIC_TOOLS=true`.
  Audit AST tambahan menolak import proses/jaringan (`subprocess`, `socket`,
  `ctypes`, ...) dan pemanggilan (`eval`, `exec`, `os.system`, ...).
  `description` tool tidak lagi bisa keluar dari docstring file, dan nama
  tool reserved (`__init__`) ditolak.
- **Permission gate fail-closed.** `handle_permission_callback` dulu menelan
  error `query.answer()` lalu tetap memproses approval — non-pemilik bisa
  menyetujui bila API Telegram gagal. Kini ownership dicek terpisah dan
  gagal = ditolak.
- **Secrets pribadi dipisah dari repo.** `alfa/core/config.py` memuat
  `ALFA_SECRETS_FILE` (default `~/.config/alfa/secrets.env`) sebelum `.env`;
  loader memperingatkan permission yang terlalu terbuka. Env proses tetap
  menang.
- **Data domain Apex diekstrak.** Cluster, constraint simbolik Lahat,
  template fast-path, dan peta nama mandor dipindah ke `alfa/config/domain.py`
  dengan override `ALFA_TRACKED_CLUSTERS` / `ALFA_DOMAIN_CONSTRAINTS_JSON`.
- **Hardcoded path `/home/fahmial/...` dihapus** dari `telecom_tools`,
  `media/av.py`, `system/integrations.py`, dan `cli/server_manager.py`
  (kini `~`/env-based).
- **Regression tests:** canary tidak mengeksekusi top-level code tanpa
  opt-in, smoke test `os._exit()` tidak mematikan parent, default
  `hot_loaded=false`, approval non-pemilik ditolak saat `answer` gagal, dan
  hierarki secret (private > repo > process) diverifikasi.

### Refactor — memecah monolit & menyatukan schema tool (2026-11-10)
- **`alfa/tools/telecom_tools.py` (3.537 baris) → paket `alfa/tools/telecom_tools/`**
  (`_common`, `boq`, `maps`, `briefing`, `documents`, `ledger`, `relay`,
  `whatsapp`). Import path publik tidak berubah; 37 schema tool diverifikasi
  identik sebelum/sesudah.
- **`alfa/tools/system/integrations.py` (1.073 baris) → paket
  `alfa/tools/system/integrations/`** (`_api`, `productivity`, `whatsapp`,
  `bot_control`, `android`, `database_query`).
- **Satu sumber kebenaran schema tool.** `alfa/core/schema_types.py` kini
  dipakai `alfa/tools/registry.py` dan `alfa/core/brain/tool_schema.py`
  (sebelumnya implementasi dobel). Anotasi string (PEP 563) ikut
  diresolusi → 35 parameter di 20 tool kini punya tipe JSON yang benar
  (`integer`/`boolean`/`array`), bukan selalu `"string"`.
- **`except Exception` yang diam** di jalur kritis (permission gate, brain
  tool exec, metrik, DB, swarm, Apex) kini mencatat log; 135 handler senyap
  tetap ter inventorisasi oleh `scripts/lint_budget.py` (988 instans, gate
  CI).

### Security & Quality (P3) — allowlist perintah, OAuth CSRF fix, deliberasi terstruktur, coverage 57% (2026-10-20, putaran 7)
Menutup 5 item tersisa dari audit keamanan: jalur prompt-injection → shell,
OAuth CSRF di MCP, kebocoran metrik dashboard, "diskusi" swarm yang tak
terukur, dan cakupan test.

- **P3-1 — Prompt-injection → shell ditutup dengan allowlist perintah.**
  `POST /api/agents/{id}/execute` meneruskan output LLM mentah ke
  `execute_bash_command`; jalur fallback bahkan mengeksekusi **instruksi user
  mentah** sebagai shell hanya karena mengandung kata "git"/"ls". Module baru
  `alfa/security/command_policy.py` menerapkan kebijakan deny-by-default:
  allowlist binary (segmen pipeline diperiksa satu per satu), daftar binary
  terlarang (`sudo`, `systemctl`, `crontab`, `docker`, `ssh`, ...), deteksi
  chaining ke shell (`curl | sh`, `python -c`), path sensitif
  (`~/.ssh`, `/etc`), dan pola destruktif (`rm -rf /`, `chmod 777 /`,
  `dd of=/dev/`). Diterapkan di endpoint eksekusi agent dan di jalur
  forced-JSON swarm.
- **P3-2 — OAuth CSRF di MCP client diperbaiki.** `finish_connect` tidak
  pernah memvalidasi parameter `state` — siapa pun bisa menyelesaikan flow
  dengan authorization code miliknya sendiri dan mengikat tokennya ke entri
  server korban. Kini `state` dibandingkan dengan nilai tersimpan memakai
  `secrets.compare_digest`; `KeyError` pada entri store yang tidak lengkap
  juga hilang.
- **P3-3 — `/api/metrics` tidak lagi publik.** Endpoint ini membocorkan
  CPU/RAM/disk, RSS proses, jumlah thread, dan statistik connection pool ke
  siapa pun yang bisa menjangkau. `/docs`, `/redoc`, dan `/openapi.json`
  juga dilindungi (memetakan seluruh permukaan endpoint).
- **P3-4 — Diskusi swarm jadi terstruktur & terukur.** Sebelumnya "diskusi"
  hanya prompt-chain sekuensial: satu panggilan LLM terakhir menulis
  "konsensus" dan persentase konsensus di UI adalah heuristik atas string
  tahap. Module baru `alfa/swarm/deliberation.py` memberi: **proposal**
  (posisi + bukti + keyakinan per agen), **pemungutan suara** sejak putaran
  ke-2, **tally dihitung mekanis**, **dissent tercatat**, dan konteks yang
  dipangkas ke batas karakter (sebelumnya seluruh riwayat obrolan dikirim
  setiap giliran → prompt tumbuh O(putaran × agen × panjang)). Hasil rapat
  kini membawa `vote_tally`, `proposals`, `dissent`, dan
  `consensus_agreement`.
- **P3-5 — Cakupan test 54,23% → 57,00%** dengan 6 modul test baru
  (`test_rag_tools.py`, `test_swarm_deliberation.py`, `test_swarm_engine.py`,
  `test_brain_agentic.py`, `test_mcp_and_admin.py`, `test_tools_layer.py`,
  `test_bot_layer.py`, `test_dashboard_api.py`): perilaku 8 tool RAG/vector
  yang dulu tak terlihat model, loop otak agentik (HTTP client palsu),
  parser/poll swagger, validasi perintah, gate admin per endpoint, dan
  helper bot. `docs/CODE_QUALITY.md` diperbarui dengan daftar area yang
  masih belum tercover.

### Quality & Hardening (P1 + P2) — XSS, RBAC default-deny, registry SSOT, ES modules (2026-10-20, putaran 6)
Melanjutkan P0 (7 celah keamanan tertutup) dengan perbaikan kualitas &
struktur yang tersisa. Semua gate tetap hijau: ruff, mypy 0/251 file, bandit
0 Medium/0 High, lint budget 782 (turun dari 785), 1.098 uji, coverage 54,20%.

- **P1-8 — Stored XSS di dashboard (Lapis 1: sanitasi):**
  output LLM (rapat, chat, consensus) disimpan ke DB lalu dirender lewat
  `marked.parse()` → `innerHTML` tanpa sanitasi. Sekarang semua pemanggilan
  lewat `safeMarkdown()` (marked → DOMPurify), `escHtml()` lengkap
  (`& < > " '`) menggantikan `escAttr()` yang hanya escape 3 karakter,
  definisi ganda `escAttr` di `app.js` dihapus (versi `app.js` diam-diam
  menimpa versi `state.js` untuk SELURUH halaman), dan ~20 titik interpolasi
  mentah (judul rapat, nama agen, ringkasan eksekusi, produk affiliate,
  secret vault, finding keamanan, hasil scraper, Google Drive, katalog tool)
  kini di-escape.
- **P1-8 — Lapis 2: Content-Security-Policy.** Middleware `CSPNonceMiddleware`
  menambah CSP ketat (`default-src 'self'`, `script-src` dengan nonce untuk
  2 script inline, tanpa `'unsafe-inline'`) plus `X-Content-Type-Options`,
  `Referrer-Policy`, `X-Frame-Options`. DOMPurify dimuat dari CDN versi
  ter-pin.
- **P1-9 — RBAC default-deny pada endpoint sensitif.** 25 endpoint mutating
  yang sebelumnya tanpa gate kini memakai `dependencies=[Depends(require_admin)]`
  (eksekusi agent/swarm, rapat, antrean misi, broadcast affiliate, kredensial
  & upload Google Drive, WhatsApp, situs, resume checkpoint, passkey
  register/delete, eksekusi tool & plugin). Penolakan izin di
  `/api/tools/execute` tidak lagi ditelan `except Exception` → HTTP 200
  dengan status "error" (sekarang 403). `public_paths` memakai pencocokan
  PERSIS — sebelumnya prefix match membuat `/docs` dan seluruh `/api/v1/*`
  publik (openapi.json memetakan permukaan API ke publik).
- **P1-10 — Registry tool jadi sumber kebenaran tunggal.** Daftar manual
  165 tool menimpa decorator `@register_tool`, sehingga 8 tool RAG/vector
  (`search_vector_memory`, `graph_rag_query_multi_doc`, dll) TIDAK PERNAH
  terlihat model. Sekarang `TOOL_REGISTRY` = SSOT: `sync_available_from_registry()`,
  `sync_registry_from_available()`, `sync_domains_from_registry()`. Semua
  173 tool punya metadata + risk tier.
- **P1-11 — Eksekusi tool ganda & timeout yang tidak membatalkan.**
  `except TypeError` tidak bisa membedakan mismatch signature vs `TypeError`
  di dalam body tool → tool dengan efek samping jalan DUA KALI. Sekarang
  signature dicek (`inspect.signature().bind()`) SEBELUM pemanggilan.
  `TOOL_EXEC_TIMEOUT` tidak membatalkan apa pun (blok `with ThreadPoolExecutor`
  menunggu worker selesai → 300s × 24 iterasi). Sekarang pool modul-level
  dipakai ulang + `asyncio.wait_for` di pemanggil.
- **P1-12 — Tipe JSON parameter tool.** `list[str]`/`dict`/`Optional` sebelumnya
  jatuh ke "string" → model mengirim "a,b,c" untuk parameter list →
  TypeError. Sekarang dipetakan via `typing.get_origin/get_args`.
- **P1-13 — Rate limiter yang benar-benar di-enforce.** `allowed` sebelumnya
  dihitung lalu dibuang. Sekarang brain mengembalikan pesan kuota ke user;
  `api_token_usage` dapat kolom `user_id` sehingga budget benar-benar per-user
  (sebelumnya dijumlahkan global). Query budget & usage dipisah agar tabel
  `user_budgets` yang belum ada tidak menihilkan pemakaian.
- **P1-14 — Budget swarm aktif + circuit breaker terpasang.**
  `ALFA_SWARM_TASK_TIMEOUT`/`ALFA_SWARM_MAX_STEPS` default `0` (nonaktif) →
  sekarang 1800s / 40 langkah. `ALFA_SWARM_JUDGE` default `auto` (LLM judge
  per langkah) → `mechanical` (bukti filesystem, hemat kuota). Circuit breaker
  kini dipakai di swarm: model 429/503 diberi cooldown & dilewati.
- **P2-15 — SPA jadi ES module asli.** 13 `<script>` klasik → 1
  `<script type="module">` dengan import/export eksplisit. 74 guard
  `typeof x === 'function'` (yang menyembunyikan dependensi hilang) dihapus;
  graf dependensi kini bisa dianalisis statis & divalidasi test. API global
  untuk handler inline HTML (143 di `index.html` + 49 yang dibangun di JS)
  dipertahankan lewat *global bridge* yang eksplisit di tiap file.
  `scripts/es_modules.py` mendokumentasikan & mereproduksi transformasinya.
- **P2-16 — State swarm per-sesi.** `MEETING_RUNNING` & flag pembatalan
  global → registry per `session_id`. Dua rapat paralel tidak lagi saling
  mematikan flag (cancel untuk sesi yang masih berjalan pernah dijawab
  "tidak ada sesi aktif"), dan cancel satu sesi tidak membatalkan sesi lain.
- **P2-18 — Resolusi path DB tunggal.** Tiga resolver terpisah (core,
  permission store, vault) digabung ke `alfa/core/db/paths.py`. Permission
  store sebelumnya mengabaikan `DATABASE_URL` → bisa mendarat di DB berbeda
  dari data yang dilindunginya.
- **P2-19 — Angka yang melenceng diperbaiki.** README "162 tools" → 173,
  "794 uji" → 1.098, "RBAC admin di 15 endpoint" → default-deny di seluruh
  endpoint mutating sensitif, `app.py` "148 native tools" → 173, judul tab
  "126 Tools Catalog" → diisi dari runtime, `docs/CODE_QUALITY.md` diperbarui
  (coverage 54,20%, 1.098 uji, mypy 0, bandit 0/0).

### Security (P0) — 7 celah keamanan kritis ditutup (2026-10-19, putaran 5)
Audit keamanan menemukan 7 celah yang bisa dieksploitasi. Semuanya kini
ditutup, dengan regression test di `tests/test_p0_security.py` (29 test).

- **P0-1 — Sandbox Docker bisa di-escape jadi akses full host FS.**
  `working_dir="/"` membuat container mendapat mount `-v /:/workspace -v /:/`
  → seluruh host filesystem read-write di dalam "sandbox", berjalan sebagai
  UID host. Kini `working_dir` WAJIB lolos containment check terhadap root
  yang diizinkan (`ALFA_SANDBOX_ROOT`; default: folder kerja ALFA saja).
  Root `/`, `$HOME`, dan nenek moyang `$HOME` selalu ditolak. Mount
  `host:host` ke path di luar root dihapus; root lain di-mount pada path
  sisi-container (`/alfa/rootN`).
- **P0-2 — `execute_python_sandbox` diam-diam jatuh ke host.** Berbeda
  dengan `execute_bash_command` yang menolak, jalur Python hanya mem-log
  warning lalu menjalankan kode AI dengan hak akses penuh mesin. Kini
  **fail-closed**: tanpa Docker, kedua sandbox menolak (kecuali
  `ALFA_ALLOW_HOST_EXEC=true`). Pengecekan dipindah sebelum file script
  ditulis agar tidak ada sisa kode di disk.
- **P0-3 — Trust score self-escalate ke tier CRITICAL dalam 1 panggilan.**
  `base_ratio = safe/total` membuat satu approval tool LOW menghasilkan
  trust 1.0, dan `trust >= 0.9` auto-approve `ssh_execute_command`/
  `clean_system_storage` (CRITICAL). Kini trust dihitung **per
  `(chat_id, tier)`** (tabel `user_tier_trust`), auto-approve **tidak pernah**
  menambah skor, dan tiap tier mensyaratkan jumlah persetujuan eksplisit
  manusia minimum (`PERMISSION_GATE_MIN_APPROVALS_*`).
- **P0-4 — 136/165 tool tak terklasifikasi dan default-nya MEDIUM.**
  `vault_delete_secret` (hapus secret terenkripsi) hanya MEDIUM. Kini
  `DEFAULT_TIER = HIGH` (fail-closed) dan **seluruh 165 tool** punya entri
  eksplisit di `TOOL_CLASSIFICATION`; `vault_delete_secret` = CRITICAL,
  `vault_get_secret`/`vault_store_secret`/`execute_python_sandbox` = HIGH,
  `read_local_file` turun dari LOW ke MEDIUM (bisa membaca `.env`).
- **P0-5 — Permission gate dilewati di 3 jalur produksi.** `approval_gate=None`
  membuat tool berjalan tanpa human-in-the-loop; jalur fallback provider
  Telegram (`try_alt_provider_keys`) memakai **165 tools tanpa gate**,
  `memory/reflection.py` (job background) punya akses ke
  `vault_delete_secret`, dan `swarm/llm_client.py` memakai 14 tools tanpa
  gate. Kini **deny-by-default**: tanpa gate → tool ditolak; gate yang
  melempar error → juga ditolak (fail-closed, sebelumnya fail-open). Gate
  diteruskan ke jalur fallback, `reflection.py` diberi `tools_schema=[]`, dan
  swarm memakai gate headless (`swarm_headless_gate`).
- **P0-6 — Dashboard API terbuka total bila `DASHBOARD_AUTH_TOKEN` kosong.**
  `if DASHBOARD_AUTH_TOKEN and path.startswith("/api/")` membuat seluruh
  `/api/*` terbuka tanpa autentikasi. Kini **fail-closed**: semua `/api/*`
  wajib punya session valid/token. Escape hatch development lokal
  `ALFA_INSECURE_LOCAL=true` (klien lokal saja, tidak berlaku bila token
  diset, boot ditolak saat bind `0.0.0.0/::`). `require_admin` ikut
  fail-closed. Ceremony passkey login (`/api/auth/webauthn/login/*`) kini
  publik agar login tetap bisa dipakai.
- **P0-7 — `alfa/security` mengekspor API keamanan palsu.** `encrypt_api_key`
  mengembalikan plaintext dan `is_command_blocked` selalu `False`, keduanya
  diekspor di `__all__`. Stub diganti implementasi yang meneruskan ke
  modul asli (`alfa.core.db.crypto` AES-256-GCM,
  `alfa.tools.system.constants` blocklist). `encrypt_key` kini **fail-closed**
  (melempar `CryptoUnavailableError`) alih-alih menyimpan API key plaintext
  tanpa error dan tanpa log.
- **Bonus — CI security gate kembali hijau:** 2 temuan Bandit Medium
  (`B310` di `alfa/bot/proactive.py`, `B608` di `alfa/memory/graph_rag.py`)
  diselesaikan → `bandit -r alfa plugins -ll` = 0 Medium/0 High, exit 0.

### Added, Refactored & Hardened — SPA Modularization + Playwright Visual Snapshots, BLE001 < 800 & Coverage Gate 50%+ (2026-10-19, putaran 4)
- **Part A — Modularisasi SPA + Playwright Visual & DOM Snapshot Gate:**
  - Memasang Chromium headless di Playwright (`PLAYWRIGHT_HOST_PLATFORM_OVERRIDE=ubuntu24.04-x64`) dan membangun suite regresi visual & metrik tata letak DOM di `tests/test_spa_playwright_snapshots.py` pada 4 lebar viewport (`375px`, `768px`, `1024px`, `1440px`) beserta verifikasi interaksi tab dan tombol approve eksekusi.
  - Memecah monolit `static/js/app.js` dari **5.814 baris menjadi 3.679 baris (−2.135 baris / −36,7%)** ke dalam 5 modul domain terfokus di `static/js/modules/`:
    1. `static/js/modules/pipelines_sites.js` (550 baris) — Workflow Pipelines DAG Canvas & Sites Gallery
    2. `static/js/modules/gdrive.js` (429 baris) — Google Drive Cloud Backup & Explorer
    3. `static/js/modules/scraper.js` (364 baris) — Universal Pro Web Scraper & Modern Scraper Lab
    4. `static/js/modules/vault_security.js` (366 baris) — Multi-Provider API Key Vault & Security Passkeys
    5. `static/js/modules/affiliate.js` (426 baris) — Affiliate Video Clipper Studio
- **Part B — Kikis `BLE001` / `TRY` Lint Budget 1056 → 782 (−274 instans tambahan; total −479 dari 1261):**
  - Menyempitkan `except Exception` menjadi tuple exception spesifik (`_MODE_ERR`, `_DC_ERR`, `_TOOL_ERR`, `_SRV_ERR`, `_PDF_ERR`, `_AV_ERR`, `_CAP_ERR`, `_HND_ERR`, `_PRO_ERR`, `_ADV_ERR`, `_EXT_ERR`, `_MGT_ERR`, `_SITE_ERR`, `_PIPE_ERR`, `_MCP_ERR`, `_VEC_ERR`, `_SCR_ERR`) di 17 modul (`alfa/bot/{mode_commands,discord_bot,handlers,proactive,advanced_commands}.py`, `alfa/core/cli/{agent_engine/tool_registry,server_manager}.py`, `alfa/mcp/client.py`, `alfa/memory/vector.py`, `alfa/pipelines/engine.py`, `alfa/tools/desktop/capture.py`, `alfa/tools/filesystem/universal_file_extractor.py`, `alfa/tools/media/{av,pdf_editor}.py`, `alfa/tools/system/{management,sites}.py`, `alfa/tools/web/scrapers.py`).
  - Menyinkronkan region budget otomatis di `pyproject.toml` via `scripts/lint_budget.py --apply` menjadi **782 instans** (di bawah target `< 800`).
- **Part C — Peningkatan Test Coverage 46,37% → 51,62% & Kenaikan Gate CI 44% → 50%:**
  - Menambahkan suite unit test cepat dan hermetik di `tests/test_coverage_boost_phase3.py` yang menguji seluruh alur perintah bot Telegram (`mode_commands`, `basic_commands`, `wa_menu`, `advanced_commands`, `SwarmProgressReporter`) serta rute FastAPI (`observability`, `meetings_routes`, `agents_routes`, `pipelines_memory`, `settings_admin`, `telemetry`, `workspace_vault`, `scrapers`).
  - Menaikkan ambang batas `--cov-fail-under=50` di `.github/workflows/ci.yml` dan `fail_under = 50` di `pyproject.toml`.

### Fixed & Hardened — Zero Mypy, Zero Bandit, BLE001 −205 & CI Sentinel (2026-10-18, putaran 3)
- **Fase 1 — `mypy` 7 → 0 error (baseline `.github/mypy-baseline.txt` = `0`):**
  seluruh 238 berkas sumber di `alfa/` kini bersih di bawah `mypy --ignore-missing-imports alfa/`. Perbaikan mencakup guard `if gemini_client is None:` pada `alfa/bot/commands/admin.py`, anotasi `dict[str, Any]` pada `alfa/dashboard/common.py`, konstruktor `types.Part(text=...)` dan guard `prompt_instruction` pada `alfa/swarm/step_executor.py`, perbaikan argumen `execute_with_healing(..., target_fn=None)` serta import `get_active_api_key` dari `alfa.core.db.keys` di `alfa/tools/media/av.py`, penyelesaian atribut shadow `_audit_mod` di `alfa/core/perm/__init__.py`, dan anotasi tipe eksplisit di `alfa/core/brain/agentic.py`, `alfa/bot/handlers/callback_router.py`, `alfa/bot/turn_executor.py`, serta `alfa/swarm/affiliate_engine.py`.
- **Fase 2 — Penyempitan `blind-except` (`BLE001`) 1261 → 1056 (−205 instans, 186 → 175 file):**
  `except Exception` generik disempitkan menjadi tuple pengecualian spesifik (`(ValueError, SyntaxError, TypeError)`, `OSError`, `sqlite3.Error`, `httpx.HTTPError`, `(InvalidTag, TypeError, ValueError)`) di `alfa/core/brain/`, `alfa/bot/turn_executor.py`, `alfa/swarm/`, `alfa/dashboard/routes/`, `alfa/integrations/`, `alfa/core/db/`, dan `alfa/core/perm/`; region budget `pyproject.toml` disinkronkan via `scripts/lint_budget.py --apply`.
- **Fase 3 — Evaluasi Modularisasi SPA & Playwright Gate:**
  instalasi binary browser Chromium Playwright diuji pada lingkungan host (`ubuntu26.04-x64`) dan ditolak upstream oleh Playwright (`ERROR: Playwright does not support chromium on ubuntu26.04-x64`); sesuai kebijakan anti-blind-refactor, monolit `static/index.html` tidak dipecah tanpa baseline snapshot visual yang valid.
- **Fase 4 — Sanitasi Bandit Medium+ 4 → 0 (`bandit -r alfa plugins -ll -q`):**
  kueri SQL cron job di `alfa/core/db/tasks.py` diubah dari f-string menjadi tuple kueri statis berparameter (`?`) sehingga bebas `B608`; pemanggilan `urllib.request.urlopen` di `alfa/mcp/client.py` dan `alfa/tools/system/sites.py` kini divalidasi skemanya (`http`/`https` saja) dan didokumentasikan di `SECURITY.md` beserta `# nosec B310`.
- **Fase 5 — Dependabot & Determinism Sentinel CI:**
  menambahkan `.github/dependabot.yml` (pembaruan mingguan `pip` & `github-actions`) serta langkah sentinel determinisme `pytest tests -p no:cacheprovider -q` 2× berturut-turut pada job `test` di `.github/workflows/ci.yml`.

### Fixed — Determinisme test & gates matang (2026-10-18, putaran 2)
- **Akar flaky GDrive dituntaskan, bukan ditambal:** `alfa/security/vault.py`
  mematok `DB_PATH` saat import — ubah `ALFA_DB_PATH` setelah import tidak
  menggeser koneksi, sehingga baris vault dari test sebelumnya bocor ke test
  berikutnya (`_detect_gdrive_auth_mode` salah "oauth"). Kini `_vault_db_path()`
  mengerjakan resolusi dinamis per koneksi (urut: pakai attr `DB_PATH` di-
  patch eksplisit; env `ALFA_DB_PATH`/`DATABASE_URL` runtime; resolver
  `alfa.core.db.connection`; fallback statis) dan `secret_store.delete_secret`
  mengikutinya. Regresi +3 test `tests/test_vault_dynamic_path.py`.
- **Seed agent default idempoten:** `init_db_sync()` kini `INSERT OR IGNORE`
  — akar error `UNIQUE constraint failed: custom_agents.name` antar-urutan
  test (auto-init saat import `alfa.core.database` bisa bersarang dengan
  init dari fixture; seed dobel kini tak baku kengeri error).
- **Coverage kini berangka & beramart:** threshold CI `--cov-fail-under=44`
  (baseline terukur pertama: **46,67%** total 26.178 statement), plus
  codecov/artifact tetap. Semua alat CI di-sematkan versinya (ruff 0.16.4,
  bandit 1.9.4, mkdocs 1.6.1/material 9.7.7, pytest 9.1.1, pytest-cov 7.1.0,
  pytest-asyncio 1.4.0) supaya gerbang deterministik lintas-tahun.
- **BLE001 1282 → 1261 (perbaikan nyata, bukan kelonggaran):** catch-all
  disempitkan bila aman − parser JSON/AST (`tool_exec`), I/O berkas & HTTP
  helpers (`whatsapp.py`), dekripsi kunci (`keys.py`, `crypto.decrypt_key`
  → `InvalidTag/TypeError/ValueError`). Sisa catch-all adalah guard
  portabilitas yang memang sepatutnya; bud mengikuti anggara.

### Fixed — Swarm scraping gate (2026-10-18)
- **Scraping hanya bila diperlukan:** sebelumnya setiap agent bernama "Research"
  / role "Intel" menjalankan `universal_deep_scraper` di **setiap langkah** —
  termasuk langkah tulis-ringkasan/analisa — dan Prime melakukannya berulang
  per SESTA run. Kini `_step_needs_deep_scrape()` membutuhkan sinyal nyata:
  instruksi langkah menyebut pengambilan data (scrape/CSV/kumpulkan data/
  marketplace, dll.) ATAU intent `is_scrape`; sinyal intent bersifat
  **sekali per (topic, agent)** dengan dedupe, instruksi eksplisit selalu
  diizinkan ulang. Non-riset tak pernah scrape. Skip terlog (PLAN: "⏭️ skip").

### Added — Backlog upgrade (2026-10-18)
- **Passkey/WebAuthn end-to-end:** endpoint register/login passkey dengan verifikasi kriptografis nyata (python-webauthn, ES256/P-256, attestation none), challenge server-side sekali-pakai, `sign_count` anti-klon, penyimpanan kredensial DB, UI `static/webauthn.html`; RP ID wajib hostname (IP ditolak) — SECURITY.md/README masa kini, bukan roadmap
- **MCP ekspansi:** transport HTTP streamable (`alfamcp/http_server.py`, token `ALFA_MCP_HTTP_TOKEN` wajib fail-closed + DNS-rebinding guard) sebagai pelengkap stdio; MCP resources `alfa://status` dan `alfa://tools/catalog`; route admin `/api/mcp/status` + handshake di uji kriptografik; test +5 kelas
- **Lint budget TRY/BLE:** rules `TRY*` & `BLE*` AKTIF penuh di ruff; utang legacy 1282 instans dipatok per-instansi di region budget `pyproject.toml` (regen `scripts/lint_budget.py --apply`; CI gagal bila instans bertambah)
- **mkdocs strict:** site material `mkdocs build --strict` hijau; registry nav 11 halaman + landing `docs/index.md` + salinan sinkron `docs/{about,security,CHANGELOG}.md` (regen `scripts/build_docs.py`); job CI Docs
- **Startup lazy:** `google.genai` (±1.4 s) tidak lagi diimpor saat boot — `alfa/bot/config.gemini_client` inilah None (dibangun saat API dipakai), `alfa/swarm/llm_client._ensure_genai()` on-demand; bootstrap import: `telegram_bot` 2135→604 ms, `dashboard.app` 2444→1174 ms; dijaga test regresi subprocess

### Changed — Arsitektur (P1)
- **Config service tunggal (`alfa/core/config.py`):** `.env` dimuat **satu kali per proses** dengan `override=False` — menggantikan 6 titik `load_dotenv()` tersebar (dashboard/common, app, bot/config, brain/client, input_automation) + helper `env_str/env_int/env_float/env_bool`
- **Anti-siklus impor (`alfa/core/notification.py`):** port notifikasi + adapter; `affiliate_engine` & `management` kini tidak mengimpor `alfa.bot` — bot mendaftarkan diri ke port saat dimuat
- **Refactor `run_agent_turn` (turn_executor):** god-function 752 baris kini pipeline bertahap — `_build_memory_block`, `_build_system_instruction`, `_prepare_tools_and_configs`, `_audit_correction_pass`, `_openai_compat_turn`, `_try_alt_provider_keys`; `run_agent_turn` jadi wrapper telemetri (turn started/finished)
- **Observability (`alfa/core/metrics.py`):** counter tool-calls/errors + latensi p50/p95 per tool + turn naik; hook di `core.brain.tool_exec._execute_tool`; terekspose di `/api/metrics` field `agent` (tanpa dependency baru)
- **Sandbox plugin subprocess (`plugins/runner.py`):** plugin dinamis default dieksekusi di child process ber-resource-limit (RLIMIT_AS/CPU), hasil JSON satu baris via fd terbackup (stdout plugin dialihkan ke stderr); override `ALFA_PLUGIN_SANDBOX=false`, timeout `ALFA_PLUGIN_TIMEOUT`
- Jalur persistence yang terdiam kini terylog (reflection)

### Docs — Ketelitian Klaim
- Klaim passkey/WebAuthn "roadmap" pada putaran ini telah digantikan implementasi nyata (lihat blok Added); klaim kini jujur termasuk batasnya (RP ID hostname, HTTPS produksi)

### Removed — Root shim legacy
- **37 file shim root dihapus** (`database.py`, `tools.py`, `web_dashboard.py`, `bot.py`, dll.) — semuanya fasad back-compat murni yang memetakan ke paket `alfa.*`; konsumen terakhir dimigrasi:
  - 17 berkas uji kini mengimpor modul nyata (mis. `import alfa.core.brain as main_brain`, `import alfa.memory.vector as vector_memory`) + string target-patch diperbaiki (`patch("vector_memory.*")` → `patch("alfa.memory.vector.*")`)
  - 3 titik kode sumber: `alfa/tools/media/av.py`, `alfa/dashboard/routes/swarm/affiliate_routes.py`, `alfa/dashboard/routes/system/workspace_vault.py` → `import alfa.video as video_generator`
  - `evals/run_evals.py` — fallback shim dibuang; memakai `alfa.bot.telegram_bot`
  - `scripts/run.sh`, `scripts/setup.sh`, `deploy/*.service` — start via `python -m alfa.dashboard.app` / `-m alfa.bot.telegram_bot` / `-m alfa.core.cli` (runner uvicorn baru `alfa/dashboard/app.py::_serve`)
- Gotcha Python tercatat: `import alfa.dashboard.app as X` mengikat **instansi FastAPI** (atribut package shadow submodule) — test memakai `importlib.import_module("alfa.dashboard.app")`
- `tests/conftest.py`: `DASHBOARD_HOST` dipaksa `127.0.0.1` (hermetik) — `.env` operator ber-host publik tidak lagi memicu boot-guard fatal saat koleksi test; test yang mengetes guard mengatur env sendiri

### Security
- **Boot guard keamanan (`alfa/core/security_boot_guard.py`):** boot bot Telegram/Discord/dashboard DITOLAK bila `ALFA_UNRESTRICTED=true` + `DASHBOARD_HOST` publik; kombinasi unrestricted+host-exec kini wajib pengakuan eksplisit (`ALFA_UNRESTRICTED_ACK=yes`)
- **WebSocket `/ws/terminal` dikeraskan:** auth wajib saat `DASHBOARD_AUTH_TOKEN` terisi; mode tanpa-token hanya loopback (127.0.0.1); validasi Origin semua channel WS (`/ws/terminal`, `/ws/logs`, `/ws/broadcast`) — menutup RCE cross-site
- **Registrasi dashboard ditutup:** setelah bootstrap, `/api/auth/register` butuh invite token sekali-pakai (`POST /api/auth/invite`, admin-only, hash-only di DB) atau sesi admin; user pertama tetap bootstrap-admin
- **Rate limit login & register** (in-memory sliding window, 429 + Retry-After)
- **`GET /api/settings` kini admin-only** dan seluruh nilai rahasia `system_settings` (OAuth Google, kredensial SA, token) direduksi menjadi flag `_set` — tidak pernah lagi dikirim via HTTP
- **`GET /api/models-for-key` kini admin-only** (proxy keluar berkunci server)
- **Sandbox Docker diputus dari jaringan:** `--network none` default (override `ALFA_SANDBOX_NETWORK`); argumen docker run dikonsolidasi ke `_docker_common_args()` (bash + python)
- `.env` contoh runtime direset ke mode aman (`ALFA_UNRESTRICTED=false`, `ALFA_ALLOW_HOST_EXEC=false`)

### Security
- **RBAC sweep mekanis:** 25+ endpoint sensitif kini `require_admin` (`/api/tools/execute`, `/api/plugins/execute`, `/api/vault/list`, `/api/workspace/{tree,file}`, `/api/artifacts/download`, `/api/security/*`, `/api/keys*`, `/api/stats`, `/api/system/home-dir`, `/api/services*`, `/api/pipelines/{run,save,enable}`, `/api/memory/{add,delete}`, `/api/brain/{export,vector/*}`, `/api/scraper/*`, `/api/chat/{model,history,export}`, passkey toggle) — regresi dikunci oleh test sweep parametrized (anonim 401/member 403)
- **Anti-spoof identitas:** header `X-User-Id`/query `user_id` hanya dipercayai di mode lokal tanpa token; mode token selalu jatuh ke whitelist `ALLOWED_USER_IDS`
- **SSRF guard (`alfa/security/net_guard.py`):** loopback/private/link-local/metadata & DNS-resolve terlarang ditolak di `download_file_from_url` + `fetch_web_page_content`; bypass eksplisit `ALFA_ALLOW_PRIVATE_FETCH`; filename unduhan disanitasi (anti path-traversal write)
- **GDrive kredensial → vault AES-256-GCM:** OAuth token & SA JSON tak lagi plaintext di `system_settings` (migrasi otomatis saat startup, hash/encrypted-only); reader/writer/auth/logout/dirutekan ke `gdrive/secret_store.py`
- **Git history termigrasi:** snapshot `agent_data.db`/`-wal`/`-shm` dipurge dari seluruh sejarah (git-filter-repo) — riwayat sekarang hanya konten live; lift paksa push `git push --force --all` diperlukan oleh owner

### Added
- 34 regression-test hardening (`tests/test_security_hardening.py`): boot guard, WS auth/origin, kebijakan registrasi, invite roundtrip, redaksi settings, argumen sandbox, rate limit
- 48 regression-test tambahan: RBAC sweep parametrized, SSRF guard, identitas anti-spoof, vault roundtrip gdrive

### Added
- Durable swarm mission queue (`alfa/swarm/queue.py`, `/api/swarm/queue/*`, worker retry-backoff)
- Opt-in LLM cache untuk generasi tanpa tool (`ALFA_LLM_CACHE`)
- OTel-lite: propagasi span via contextvars + header W3C `traceparent`
- RBAC `require_admin` pada 15 endpoint sensitif dashboard
- HMAC-SHA256 webhook + GitHub fail-closed; rotasi master key + versioning secret vault
- 20 golden eval tasks + CI offline eval gate

## [Unreleased]

### Security
- Enforce permission gate on dashboard-direct `/api/tools/execute` (403) and MCP `call_tool`
- Remove compromised `deep-translator` dependency; translate via Gemini
- Patch 19 dependency CVEs (anyio, click, mcp 1.30, pypdf 6.19) + multidict to 6.9.1 (CVE-2026-104874)
- Close shell-injection vectors (git tool args, volume, service names, ffmpeg argv)
- SSRF scheme guard on urllib scrapers; TLS verify on by default
- Redact secret-valued args in permission audit trail; bandit medium/high clean

### Added
- 46 critical-path tests (gate, trust math, vault, MCP, localhost audit)
- `ALFA_VERIFY_SSL`, `ALFA_MCP_USER_ID`, permission-gate env options

### Changed
- Split `agent_engine` and `browser` into focused subpackages
- Trust-score speed bonus now decays instead of a constant
- Test suite fully hermetic (isolated DB, no env leakage)

## [3.5.0] - 2026-09-29

### Added
- CLI coding-agent suite: /plan + /approve, /auto, /permit, /todo, /test, /git, /status, /session, /compact
- Agent runner: plan-mode read-only enforcement, tool aliases, truncated tool-call repair, malformed-call self-heal, auto-continue on pending todos, honest execution reports, run-state tracking
- run_command timeout now returns partial output; /undo no longer wipes uncommitted work
- Project memory (ALFA.md), per-tool permission store, workspace todo manager, session persistence
- 40 new tests (agent runner, reply auditor, system monitoring)

### Changed
- Decomposed monoliths: keys_models, slash_commands, direct_ai, interactive_menu, rag, monitoring, swarm engine, runner (parsing/reporting mixins)
- Version aligned to 3.5.0 across package, CLI, and docs

## [2.5.0] - 2024-12-XX

### Added
- Comprehensive test suite with conftest fixtures
- Code quality metrics and reporting
- Enhanced CI/CD with security scanning
- Bandit security scan integration
- Dependency vulnerability checking with Safety
- Black code formatting checks
- Custom pytest markers (slow, integration, security, rag, swarm)
- Test coverage reporting to Codecov
- HTML coverage artifacts

### Changed
- Updated pyproject.toml with complete tool configurations
- Enhanced pytest configuration with better coverage tracking
- Improved GitHub Actions workflows for code quality

### Fixed
- Missing conftest.py for shared test fixtures
- Incomplete test coverage reporting
- Limited security scanning in CI/CD

### Security
- Added automated security scanning with Bandit
- Integrated dependency vulnerability checks
- Enhanced whitelist enforcement testing

## [Unreleased]

### Added
- Initial release of ALFA Agent ecosystem
- 126+ tools for AI agent operations
- Swarm AI engine with multi-agent collaboration
- RAG-powered tool discovery and memory system
- Passkey-based vault engine for secure credential storage
- Web dashboard for real-time monitoring
- CLI interface for headless operations
- Multi-platform setup scripts (Linux, macOS, Windows)
- Security sandbox with whitelist enforcement
- Git sandbox for safe code execution
- LSP-based code intelligence
- Video generation capabilities
- TTS engine for voice output
- Academic researcher agent
- Affiliate marketing engine
- Universal scrapers (web, mobile, large-scale)
- Google Drive integration suite
- Permission gate for operation authorization
- Memory reflection and self-improvement
- Vector memory for semantic search
- Tracing and observability system

### Security
- Whitelist-only tool execution
- Sandboxed git operations
- Encrypted passkey vault
- Permission gates for sensitive operations
- Security auditor with automated scanning

## [0.1.0] - 2024-08-30

### Added
- Initial public release
- Core agent brain (`main_brain.py`)
- Bot framework (`bot.py`)
- Database layer with SQLite (`database.py`)
- Tools registry and execution engine
- Authentication system with passkeys
- Test suite for security and core functionality
- Documentation: README.md, INSTALL.md
- Example environment configuration (.env.example)

### Changed
- N/A

### Deprecated
- N/A

### Removed
- N/A

### Fixed
- N/A

---

## Version Guidelines

- **Major** (X.0.0): Breaking changes, major feature releases
- **Minor** (0.X.0): New features, backward-compatible improvements
- **Patch** (0.0.X): Bug fixes, security patches, minor improvements

## Release Process

1. Update version in `pyproject.toml`
2. Update this CHANGELOG with release date
3. Create git tag: `git tag -a v0.X.0 -m "Release v0.X.0"`
4. Push tag: `git push origin --tags`
5. Create GitHub release with changelog excerpt
