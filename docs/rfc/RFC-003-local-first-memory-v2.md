# RFC-003: Local-First Runtime dan Memory v2

| Field | Nilai |
|---|---|
| Status | **Proposed** — menunggu persetujuan Fahmi |
| Target | 7.1.0 |
| Tanggal | 2026-12-02 |
| Bergantung pada | RFC-001, RFC-002 |
| Pemilik | Fahmi Alfatah |
| Reviewer | — |
| Supersedes | — |

## 1. Ringkasan

RFC ini menetapkan isi rilis **7.1.0**: kebijakan **local-first** yang
terukur dan **Memory v2** sebagai lapisan recall/write di atas memori yang
sudah ada. Ini bukan penulisan ulang ke Rust, bukan penggantian SQLite, dan
bukan pemindahan seluruh sistem ke model lokal.

Dua masalah yang diselesaikan:

1. **Local-first masih parsial.** `ALFA_OFFLINE_MODE=true` hanya mengganti
   otak utama ke Ollama. Embedding masih dapat memanggil Gemini, ekstraksi
   graf memanggil Gemini langsung, dan rantai fallback provider dapat
   kembali ke cloud tanpa terlihat. Artinya "offline" saat ini bukan jaminan
   tidak ada egress.
2. **Memory belum punya satu kontrak.** Fakta (`knowledge_memory`), chunk
   dokumen (`vector_knowledge_embeddings`), graf (`graph_*`), dan ringkasan
   kompaksi berjalan sendiri-sendiri. Recall fakta masih "ambil semua baris"
   tanpa budget, tanpa skor, tanpa provenance, dan tanpa riwayat perubahan.

Pendekatan RFC ini **additive dan bertahap**:

- tambah satu kebijakan `ALFA_LOCAL_FIRST=off|prefer|strict`;
- tambah satu facade `alfa.memory.api` untuk `remember`/`recall`/`forget`;
- tambah tabel sidecar `memory_meta` dan `memory_revisions` (tidak mengubah
  tabel lama);
- integrasikan lewat feature flag `ALFA_MEMORY_V2=off|shadow|on`;
- sediakan backfill idempoten, CLI, doctor, benchmark, dan rollback.

Default 7.1.0 tetap **off** untuk kedua flag. Perilaku lama tidak berubah
sampai operator menyalakannya.

## 2. Hubungan dengan RFC Sebelumnya

| RFC | Kontribusi | Yang ditunda ke RFC ini |
|---|---|---|
| RFC-001 | Batas kernel/plugin, aturan dependensi, non-goals | Local-first dan Memory v2 disebut sebagai non-goal 7.0 |
| RFC-002 | `alfa.plugin_api` v1, `alfa.kernel`, registry, evidence lifecycle, gate CI | Local-first, Memory v2, Swarm v2 ditunda |

RFC-003 **tidak** mengubah kontrak `alfa.plugin_api` v1. Jika Memory v2
dipublikasikan sebagai capability plugin, kontraknya tetap mengikuti RFC-002.

## 3. Temuan Review Kode (2026-12-02)

### 3.1 Local-first saat ini

- `alfa/core/brain/client.py::get_main_brain` membaca
  `ALFA_OFFLINE_MODE` secara dinamis. Bila aktif, ia mengembalikan Ollama
  (`OLLAMA_BASE_URL` default `http://localhost:11434/v1`,
  `OLLAMA_MODEL` default `hermes3:latest`).
- `alfa/memory/vector.py::get_text_embedding_with_meta` mencoba berurutan:
  `fastembed` → `sentence-transformers` → Gemini (`gemini-embedding-001`) →
  fallback deterministik `local-subword-bm25`. Artinya:
  - bila `fastembed`/`sentence-transformers` tidak terpasang dan
    `GEMINI_API_KEY` ada, embedding **tetap keluar ke cloud** meskipun
    `ALFA_OFFLINE_MODE=true`;
  - `fastembed` belum menjadi dependensi resmi; `sentence-transformers`
    hanya ada di extra `[ml]`;
  - model lokal diinstansiasi ulang pada setiap pemanggilan (belum ada
    cache proses), sehingga biaya latensi lokal bisa lebih tinggi dari
    yang seharusnya.
- `alfa/memory/graph_rag/_llm.py` membuat klien Gemini langsung dan
  memanggil `gemini-2.5-flash` tanpa memeriksa `ALFA_OFFLINE_MODE` atau
  provider utama. Ini jalur egress yang tidak terlihat oleh kebijakan otak.
- `alfa/dashboard/routes/chat.py` mengubah `ALFA_OFFLINE_MODE` di
  `os.environ` saat toggle dashboard. Karena env proses bersifat global,
  toggle ini memengaruhi semua user dan semua request, bukan per-percakapan.
- `alfa/memory/reflection.py` memakai `get_main_brain()` sehingga ikut
  offline mode, tetapi `ALFA_MEMORY_REFLECT` dibaca saat import (tidak
  dinamis) dan tidak terdokumentasi di `.env.example`.

### 3.2 Memory saat ini

- `knowledge_memory` menyimpan fakta dengan `UNIQUE(user_id, key_topic)`.
  `save_memory_fact` melakukan `ON CONFLICT ... DO UPDATE`, sehingga isi
  lama **hilang tanpa riwayat**.
- `alfa/bot/turn_executor.py` memanggil `get_all_memories(user_id)` lalu
  menyuntikkan **seluruh** fakta ke prompt. Tidak ada ranking, budget, atau
  deduplikasi.
- Auto-RAG di `alfa/bot/pipeline/context_builder.py` hanya berjalan bila
  prompt memuat kata kunci tertentu dan panjang > 15 karakter. Hasilnya
  difilter `similarity_score >= 0.25`, tanpa skor gabungan dengan fakta.
- `vector_knowledge_embeddings` sudah menyimpan `model` dan `dimension`.
  Tabel VSS `vector_knowledge_vss` dipatok 768 dimensi; model non-768
  otomatis jatuh ke brute-force. Ini benar secara fungsi, tetapi perlu
  dinyatakan sebagai batas performa.
- `graph_entities`, `graph_relations`, `graph_entity_aliases`, dan
  `graph_communities` sudah ada, termasuk siklus konsolidasi
  (`consolidate_memory_sleep_cycle`). Belum ada metadata provenance,
  status, atau sensitivitas yang menyatukan graf dengan fakta/vektor.
- Ringkasan kompaksi (`chat_compactions`) sudah ada dan dipakai, tetapi
  tidak ikut dalam ranking memori.
- Ukuran data produksi per 2026-12-02 (hanya hitungan, tanpa isi):
  **50** fakta `knowledge_memory`, **1.495** chunk vektor, **2** relasi
  graf, **998** pesan `chat_history`. Backfill 7.1 masih kecil, tetapi
  desainnya harus siap untuk 100 ribu baris.

### 3.3 Kesenjangan yang harus ditutup

| Kesenjangan | Dampak | Ditutup di |
|---|---|---|
| Offline mode tidak mencakup embedding/graf | Data bisa keluar saat operator mengira offline | M4 |
| Tidak ada policy local-first terpusat | Setiap modul menafsirkan env sendiri | M0 |
| Recall fakta tanpa ranking/budget | Prompt membengkak, fakta lama mengalahkan yang relevan | M2/M3 |
| Tidak ada provenance/riwayat fakta | Salah fakta tidak bisa ditelusuri/dikembalikan | M1/M3 |
| Tidak ada mode shadow | Perubahan recall berisiko regresi tanpa pembanding | M2 |
| Tidak ada backfill/repair | Sidecar bisa drift dari data lama | M1/M5 |

## 4. Tujuan

1. Menyediakan **satu kebijakan local-first** yang berlaku untuk otak,
   embedding, refleksi, dan ekstraksi graf, dengan mode `off`, `prefer`,
   dan `strict`.
2. Menjamin **strict mode tidak melakukan egress** ke provider cloud untuk
   jalur yang dicakup, dan gagal tertutup bila model lokal tidak tersedia.
3. Menyediakan **satu API memori** (`remember`, `recall`, `forget`,
   `consolidate`, `health`) yang membungkus penyimpanan lama tanpa
   memindahkan data.
4. Membuat recall **berbasis ranking, budget, dan provenance**, dengan
   deduplikasi dan prioritas pinned.
5. Menyimpan **riwayat revisi** fakta sehingga update tidak menimpa tanpa
   jejak.
6. Menyediakan **shadow mode** untuk membandingkan recall lama vs baru
   sebelum diaktifkan.
7. Menjaga **zero regression**: dengan flag off, perilaku, skema lama, dan
   format output tidak berubah.

## 5. Non-Goals 7.1

- Menulis ulang ALFA ke Rust atau mengganti SQLite/PostgreSQL.
- Memisahkan distribusi fisik `alfa-kernel`/`alfa-telegram`/`alfa-dashboard`.
- Container isolation default-on, signature audit, atau marketplace plugin.
- Swarm v2 (dijadwalkan 7.2).
- Sinkronisasi memori lintas perangkat atau cloud memory sync.
- Enkripsi at-rest baru untuk isi memori (selain vault kunci yang sudah ada).
- Menjamin seluruh tool eksternal (web, WhatsApp, Drive, Telegram) berjalan
  offline. Local-first hanya mencakup otak, embedding, refleksi, dan
  ekstraksi graf.
- Per-user/per-request policy. 7.1 memakai policy proses (env), sama seperti
  `ALFA_OFFLINE_MODE` saat ini.
- Menghapus atau menulis ulang tabel memori lama.
- Mengubah perilaku `wa-sheets-bot` atau sesi WhatsApp.

## 6. Keputusan Arsitektur

### 6.1 Prinsip

1. **Policy, bukan rewrite.** Semua jalur cloud melewati satu helper
   kebijakan; tidak ada modul yang membaca `ALFA_LOCAL_FIRST` sendiri-sendiri.
2. **Additive.** Tabel lama tetap menjadi sumber kebenaran di 7.1. Tabel
   baru hanya menyimpan metadata, revisi, dan indeks bantu.
3. **Off by default.** `ALFA_LOCAL_FIRST=off` dan `ALFA_MEMORY_V2=off`
   mempertahankan perilaku 7.0.
4. **Shadow sebelum on.** Recall baru dihitung dan dibandingkan tanpa
   mengubah output sampai benchmark dan log shadow bersih.
5. **Fail closed untuk strict.** Bila model lokal tidak tersedia, strict
   tidak diam-diam memakai cloud.
6. **Bisa di-rollback per PR.** Setiap perubahan punya kill switch dan
   tidak ada migrasi destruktif.

### 6.2 Kebijakan `ALFA_LOCAL_FIRST`

| Mode | Otak | Embedding | Refleksi/graf | Fallback cloud |
|---|---|---|---|---|
| `off` (default) | Perilaku lama | Perilaku lama | Perilaku lama | Boleh, seperti sekarang |
| `prefer` | Utamakan model lokal bila `ALFA_LOCAL_BRAIN_MODEL` diisi | Utamakan backend lokal | Utamakan otak lokal | Boleh, dicatat sebagai `cloud_fallback` |
| `strict` | Hanya Ollama/model lokal | Hanya lokal (Ollama/fastembed/sentence-transformers/subword) | Hanya lokal; graf memakai regex bila LLM lokal tidak ada | **Dilarang** untuk jalur yang dicakup |

Catatan kompatibilitas:

- `ALFA_OFFLINE_MODE=true` **tetap** berarti "otak utama Ollama" seperti
  sekarang. 7.1 tidak mengubah semantiknya secara diam-diam.
- Doctor memberi **warning** bila `ALFA_OFFLINE_MODE=true` tetapi
  `ALFA_LOCAL_FIRST=off`, karena embedding/graf masih bisa keluar.
- Operator yang ingin jaminan penuh memakai `ALFA_LOCAL_FIRST=strict`.
- Keputusan apakah `ALFA_OFFLINE_MODE=true` otomatis menjadi strict
  diajukan di §16 (butuh persetujuan Fahmi).

Helper baru `alfa/core/local_first.py` (stdlib-only, import ringan):

```python
Mode = Literal["off", "prefer", "strict"]
Kind = Literal["brain", "embedding", "reflection", "graph"]

def mode() -> Mode: ...
def allows_cloud(kind: Kind) -> bool: ...
def local_brain_config(override_model: str | None = None) -> dict[str, Any]: ...
def describe() -> dict[str, Any]: ...  # untuk doctor, tanpa secret
```

`mode()` membaca env saat dipanggil (bukan saat import) agar toggle dashboard
dan test tetap mungkin. Nilai tidak valid diperlakukan `off` + warning sekali
per proses.

### 6.3 Resolusi otak

Urutan `get_main_brain` menjadi:

1. `ALFA_LOCAL_FIRST=strict` → konfigurasi Ollama lokal
   (`ALFA_LOCAL_BRAIN_MODEL` atau `OLLAMA_MODEL`, `ALFA_LOCAL_BRAIN_URL`
   atau `OLLAMA_BASE_URL`).
2. `ALFA_LOCAL_FIRST=prefer` dan `ALFA_LOCAL_BRAIN_MODEL` diisi →
   konfigurasi Ollama lokal.
3. `ALFA_OFFLINE_MODE=true` → perilaku lama (Ollama).
4. Override key / pointer vault / kunci aktif / `.env` → perilaku lama.

Di `strict`, `try_alt_provider_keys` dan `fallback_chain` Gemini tidak boleh
dijalankan. Implementasinya satu guard di adapter:

```python
if not local_first.allows_cloud("brain"):
    return ""  # lewati semua key cloud; kontrak fungsi tetap str
```

`turn_executor` juga tidak membangun `fallback_chain` cloud saat strict.
Bila Ollama mati, giliran gagal dengan pesan jelas; tidak ada fallback diam-diam.

### 6.4 Embedding lokal

Backend baru `ALFA_EMBED_BACKEND=auto|ollama|fastembed|sentence-transformers|gemini|subword`
(default `auto`). Urutan `auto`:

1. Ollama embedding bila `ALFA_OLLAMA_EMBED_MODEL` diisi
   (default endpoint `http://localhost:11434/api/embed`);
2. `fastembed` bila terpasang;
3. `sentence-transformers` bila terpasang;
4. Gemini bila `allows_cloud("embedding")`;
5. `local-subword-bm25` (selalu tersedia, deterministik).

Perubahan penting:

- Instans model `fastembed`/`sentence-transformers` di-cache per proses
  (bukan dibuat ulang setiap panggilan).
- `strict` melewati langkah 4 sepenuhnya. Bila operator memaksa
  `ALFA_EMBED_BACKEND=gemini` di strict, backend itu diabaikan, warning
  dicatat, dan rantai berlanjut ke `subword` (tidak ada egress).
- `prefer` boleh jatuh ke Gemini, tetapi mencatat
  `local_first_cloud_fallback kind=embedding` tanpa isi teks.
- Dimensi hasil disimpan apa adanya di `model`/`dimension`. Model non-768
  tetap memakai brute-force; tidak ada migrasi dimensi di 7.1.
- `ALFA_OLLAMA_EMBED_MODEL` kosong = fitur tidak aktif, sehingga default
  tidak berubah.
- Di `strict`, backend lokal **tidak boleh mengunduh model** saat runtime.
  Bila model `fastembed`/`sentence-transformers` belum ada di cache, backend
  dilewati dan warning dicatat; operator harus menyediakan model lebih dulu
  (`ollama pull` atau pre-cache). Ini mencegah egress tersembunyi saat
  inisialisasi model.

Contoh model 768 dimensi yang bisa dipakai: `nomic-embed-text` (opt-in,
tidak diunduh otomatis).

### 6.5 Egress guard

Guard diterapkan di empat titik:

| Titik | File | Perilaku strict |
|---|---|---|
| Pemilihan otak | `alfa/core/brain/client.py` | Hanya Ollama |
| Fallback provider | `alfa/bot/pipeline/provider_adapter.py` | Tidak ada key cloud |
| Rantai fallback turn | `alfa/bot/turn_executor.py` | `fallback_chain` cloud kosong |
| Embedding | `alfa/memory/vector.py` | Tidak memanggil Gemini |
| Ekstraksi graf | `alfa/memory/graph_rag/_llm.py` | Tidak memanggil Gemini; regex fallback |

Yang **tidak** dicakup strict: tool web/scraping, WhatsApp, Telegram, Google
Drive/Sheets, dan integrasi eksternal lain. Doctor harus menyatakan batas ini
secara eksplisit agar operator tidak salah paham.

### 6.6 Memory v2 = facade + sidecar

Memory v2 **bukan** tabel baru pengganti. Ia adalah:

- **facade** `alfa/memory/api.py` di atas `knowledge_memory`,
  `vector_knowledge_embeddings`, dan `graph_*`;
- **sidecar** `memory_meta` untuk status, sensitivitas, importance,
  pin, usage, dan provenance;
- **revision log** `memory_revisions` untuk fakta yang di-update;
- **ranker** yang menggabungkan kandidat fakta + dokumen + (opsional) graf.

Dengan demikian, kode lama yang menulis langsung ke tabel lama tetap
berfungsi. Sidecar bisa di-backfill kapan saja dan tidak menjadi sumber
kebenaran tunggal di 7.1.

### 6.7 Alur recall hybrid

```
query
  ├─ kandidat fakta: FTS5/BM25 knowledge_memory (fallback LIKE)
  ├─ kandidat dokumen: semantic_search(vector) top 20
  ├─ pinned facts: selalu dipertimbangkan
  └─ (graf & kompaksi tetap blok terpisah, tidak diranking di 7.1)
        ↓
  normalisasi skor + recency + importance + usage + pinned
        ↓
  deduplikasi (hash teks / Jaccard > 0.85)
        ↓
  MMR diversity (lambda 0.7, opsional)
        ↓
  budget item + token
        ↓
  MemoryHit[] dengan provenance
```

Skor default:

```
relevance  = 0.65 * hybrid_score + 0.35 * lexical_coverage
recency    = 0.5 ** (age_days / 30)
importance = meta.importance (default 0.5; preference 0.7; project 0.6)
usage      = min(1.0, log1p(use_count) / log1p(20))
score      = 0.55*relevance + 0.15*recency + 0.15*importance
           + 0.10*usage + 0.05*pinned
```

- Untuk fakta, `hybrid_score` = skor BM25/FTS yang dinormalisasi; untuk
  dokumen, `hybrid_score` = skor hybrid dense+BM25 dari `semantic_search`.
- `superseded` dikali 0.25 dan tidak pernah mengalahkan versi aktif.
- `archived` tidak masuk hasil kecuali `include_archived=True`.
- Item `sensitive` tidak dikirim ke embedding cloud di mode `prefer`;
  di `strict` semua embedding lokal.
- Tie-break deterministik: `score`, lalu `source_table`, lalu `source_id`.
- Setiap item dipotong maksimal 700 karakter agar budget adil.
- Budget default 8 item / 1.200 token (estimasi `ceil(len(text)/4)`),
  hard cap 1.5× budget. Pinned diprioritaskan, tetapi tetap dipotong.

### 6.8 Refleksi dan konsolidasi

- `reflection.py` memanggil `memory_api.remember(..., source="reflection")`
  saat Memory v2 `on`; saat `off` tetap memanggil `save_memory_fact`.
- Sebelum menulis, fakta hasil refleksi:
  - dibatasi maksimal 5 per siklus (sudah ada);
  - dideduplikasi terhadap `key_topic` yang sama;
  - disaring pola rahasia sederhana (API key/token) sebelum disimpan;
  - diberi `sensitivity` default `normal`, dapat dinaikkan bila pola
    terdeteksi.
- `consolidate()` memanggil siklus graf yang sudah ada
  (`consolidate_memory_sleep_cycle`) dan memperbarui `memory_meta`
  (alias/merge). Tidak ada penghapusan otomatis di 7.1.
- Penjadwalan konsolidasi tidak berubah; tetap manual/cron yang ada.

## 7. Kontrak Konfigurasi

| Env | Nilai | Default | Catatan |
|---|---|---|---|
| `ALFA_LOCAL_FIRST` | `off`, `prefer`, `strict` | `off` | Policy proses; dibaca dinamis |
| `ALFA_MEMORY_V2` | `off`, `shadow`, `on` | `off` | `shadow` hanya membandingkan, tidak mengubah output |
| `ALFA_LOCAL_BRAIN_MODEL` | string | kosong | Model Ollama untuk prefer/strict |
| `ALFA_LOCAL_BRAIN_URL` | URL | `OLLAMA_BASE_URL` | Endpoint OpenAI-compatible |
| `ALFA_EMBED_BACKEND` | `auto`, `ollama`, `fastembed`, `sentence-transformers`, `gemini`, `subword` | `auto` | Backend embedding |
| `ALFA_OLLAMA_EMBED_MODEL` | string | kosong | Mengaktifkan embedding Ollama |
| `ALFA_MEMORY_RECALL_ITEMS` | int | `8` | Maks item |
| `ALFA_MEMORY_RECALL_TOKENS` | int | `1200` | Budget token |
| `ALFA_MEMORY_RECALL_HALFLIFE_DAYS` | int | `30` | Recency decay |
| `ALFA_MEMORY_BACKFILL_BATCH` | int | `200` | Batch backfill |
| `ALFA_MEMORY_SHADOW_SAMPLE` | float `0..1` | `0.1` | Fraksi giliran yang dibandingkan di shadow |
| `ALFA_MEMORY_REVISIONS_KEEP` | int | `20` | Revisi per key |
| `ALFA_MEMORY_REVISIONS_DAYS` | int | `365` | Retensi revisi |

Semua env baru ditambahkan ke `.env.example` dengan komentar yang jelas.
Tidak ada env lama yang dihapus atau diubah default-nya.

## 8. Data Model Aditif

Dibuat lazy oleh `ensure_memory_schema()` hanya saat `ALFA_MEMORY_V2 != off`
atau saat CLI/backfill dipanggil. Tidak ada `ALTER TABLE` pada tabel lama.

### 8.1 `memory_meta`

```sql
CREATE TABLE IF NOT EXISTS memory_meta (
    source_table TEXT NOT NULL,          -- knowledge_memory | vector_knowledge_embeddings | graph_entities | graph_relations
    source_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    sensitivity TEXT NOT NULL DEFAULT 'normal',  -- normal | personal | sensitive
    importance REAL NOT NULL DEFAULT 0.5,
    confidence REAL NOT NULL DEFAULT 1.0,
    pinned INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',       -- active | superseded | archived
    use_count INTEGER NOT NULL DEFAULT 0,
    last_used_at DATETIME,
    valid_from DATETIME DEFAULT CURRENT_TIMESTAMP,
    valid_until DATETIME,
    superseded_by_table TEXT,
    superseded_by_id INTEGER,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (source_table, source_id)
);
CREATE INDEX IF NOT EXISTS idx_mm_user_status
    ON memory_meta(user_id, status, sensitivity);
CREATE INDEX IF NOT EXISTS idx_mm_user_used
    ON memory_meta(user_id, last_used_at);
```

Catatan:

- `source_id` selalu integer; semua tabel sumber memakai primary key integer.
- `source_table` divalidasi terhadap allowlist di kode
  (`knowledge_memory`, `vector_knowledge_embeddings`, `graph_entities`,
  `graph_relations`); nilai lain ditolak sebelum query.
- Baris sumber yang belum punya `memory_meta` diperlakukan sebagai
  `active`/`normal`/`importance=0.5`. Sidecar bersifat opsional, bukan
  prasyarat recall.
- Tidak ada foreign key lintas tabel karena sumbernya heterogen dan SQLite
  tidak konsisten menegakkan FK saat migrasi.
- `metadata_json` untuk data masa depan (mis. `embedding_model`, `lang`,
  `source_url`) tanpa perlu migrasi kolom.

### 8.2 `memory_revisions`

```sql
CREATE TABLE IF NOT EXISTS memory_revisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    source_table TEXT NOT NULL,
    source_id INTEGER NOT NULL,
    key_topic TEXT NOT NULL,
    category TEXT NOT NULL,
    content TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    replaced_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    reason TEXT NOT NULL DEFAULT 'update'
);
CREATE INDEX IF NOT EXISTS idx_mr_user_topic
    ON memory_revisions(user_id, key_topic, replaced_at);
```

- Ditulis sebelum `knowledge_memory` di-upsert.
- `content_hash` = SHA-256 isi; dipakai untuk mendeteksi update idempoten.
- Retensi: `ALFA_MEMORY_REVISIONS_KEEP` per `key_topic` dan
  `ALFA_MEMORY_REVISIONS_DAYS`; pemangkasan lewat CLI `alfa memory prune`,
  bukan otomatis saat write.
- `forget(hard=True)` menghapus baris `knowledge_memory`, `memory_meta`, dan
  seluruh `memory_revisions` terkait; `forget` soft hanya mengubah status
  dan mempertahankan revisi.

### 8.3 Backfill

- `ensure_memory_schema()` idempoten.
- Backfill memindai `knowledge_memory`, `vector_knowledge_embeddings`,
  `graph_entities`, dan `graph_relations` dengan `INSERT OR IGNORE`.
- Batch default 200, resumable per `source_table` berdasarkan
  `source_id > last_id`.
- Mode `--repair` menghapus `memory_meta` yatim yang `source_id`-nya sudah
  tidak ada (mis. chunk lama setelah re-ingest dokumen). `memory_revisions`
  tidak ikut dihapus.
- `--dry-run`, `--limit`, `--json`, dan `--resume` tersedia.
- Tidak menulis ulang tabel lama. Verifikasi: jumlah baris lama sebelum =
  sesudah, `PRAGMA integrity_check` = `ok`.
- Backfill 1.495 chunk + 50 fakta diperkirakan < 2 detik di mesin
  referensi; target 100 ribu baris < 5 menit.

## 9. API Memori

```python
# alfa/memory/api.py
@dataclass(frozen=True)
class MemoryHit:
    source: str                 # fact | document
    source_table: str
    source_id: int
    title: str
    text: str
    category: str
    score: float
    reasons: tuple[str, ...]
    sensitivity: str
    updated_at: str | None

@dataclass(frozen=True)
class RecallResult:
    items: tuple[MemoryHit, ...]
    candidates: int
    token_estimate: int
    mode: str                   # off | shadow | on
    degraded: bool
    latency_ms: float

def remember(user_id: int, key_topic: str, content: str,
             category: str = "general", source: str = "manual",
             sensitivity: str = "normal",
             importance: float | None = None) -> MemoryHit: ...

def recall(user_id: int, query: str, limit: int | None = None,
           token_budget: int | None = None,
           categories: list[str] | None = None,
           include_archived: bool = False) -> RecallResult: ...

def forget(user_id: int, key_topic: str | None = None,
           source_table: str | None = None, source_id: int | None = None,
           hard: bool = False) -> int: ...

def consolidate(user_id: int, **kwargs) -> dict[str, Any]: ...
def health(user_id: int | None = None) -> dict[str, Any]: ...
```

Aturan:

- `remember` membaca baris lama (bila ada), memanggil
  `database.save_memory_fact_sync`, lalu menulis `memory_meta` dan
  `memory_revisions`. Refleksi async memanggilnya lewat
  `asyncio.to_thread` agar event loop tidak terblokir.
- `recall` tidak menulis konten; pada mode `on` ia boleh memperbarui
  `last_used_at`/`use_count` secara best-effort (gagal tidak fatal). Pada
  `shadow`, update usage dimatikan agar tidak ada write sidecar.
- `forget` default **soft** (`status='archived'`). `hard=True` hanya
  tersedia lewat CLI/admin, bukan tool chat biasa.
- Semua fungsi memfilter `user_id`; tidak ada query lintas user.
- `health` mengembalikan jumlah per status, jumlah revisi, ukuran tabel,
  dan mode aktif; tidak mengembalikan isi memori.

Tool lama tetap kompatibel:

| Tool | Saat v2 off | Saat v2 on |
|---|---|---|
| `save_knowledge_memory` | `database.save_memory_fact_sync` | `memory_api.remember` |
| `search_knowledge_memory` | `database.search_memories_sync` | `memory_api.recall` (fakta + dokumen) |
| `semantic_search_vector_brain` | `vector.semantic_search` | Tidak berubah |

Kontrak output tool dipertahankan: `save_knowledge_memory` tetap
mengembalikan `{"status", "message"}`, dan `search_knowledge_memory` tetap
mengembalikan `{"status", "memories": [...]}` dengan field lama
(`category`, `key_topic`, `content`, `updated_at`). Field baru (`source`,
`score`) hanya ditambahkan, tidak menggantikan. Saat v2 `on`,
`get_all_memories` dan menu memori menyembunyikan status `archived`; saat
v2 `off`, query lama tidak berubah.

## 10. Integrasi Runtime

| Titik | Perubahan | Risiko |
|---|---|---|
| `alfa/bot/turn_executor.py` | Branch `ALFA_MEMORY_V2`: off = legacy; shadow = legacy + bandingkan v2 di latar; on = pakai `RecallResult` | Sedang |
| `alfa/bot/pipeline/context_builder.py` | `build_memory_block(..., recall_result=None)`; bila diisi, pakai item v2 dan lewati Auto-RAG ganda; default None = perilaku lama | Rendah |
| `alfa/memory/reflection.py` | `remember(source="reflection")` saat on; legacy saat off | Rendah |
| `alfa/tools/memory_tools.py` | Route ke API saat on; legacy saat off | Rendah |
| `alfa/core/brain/client.py` | Tambah cabang local-first di atas logika lama | Sedang |
| `alfa/bot/pipeline/provider_adapter.py` | Guard cloud fallback saat strict | Tinggi |
| `alfa/bot/turn_executor.py` | `fallback_chain` cloud kosong saat strict | Tinggi |
| `alfa/memory/vector.py` | Backend embedding + cache + guard | Sedang |
| `alfa/memory/graph_rag/_llm.py` | Guard strict; regex fallback | Rendah |
| `alfa/core/cli/doctor.py` | Tampilkan mode, backend, status Ollama, jumlah tabel | Rendah |
| `alfa/core/cli/app.py` | Subcommand `alfa memory status|backfill|recall|prune` | Rendah |

### 10.1 Shadow mode

Saat `ALFA_MEMORY_V2=shadow`:

- `turn_executor` tetap memakai `get_all_memories` + Auto-RAG lama;
- setelah balasan terkirim, `memory_api.recall` dijalankan sebagai task
  latar (sampling `ALFA_MEMORY_SHADOW_SAMPLE`, default 10%) agar latensi
  user tidak bertambah;
- log ringkas (tanpa isi memori/query):
  `memory_v2_shadow legacy=12 v2=8 overlap5=0.60 latency_ms=42 degraded=0`;
- tidak ada write sidecar dari shadow (kecuali backfill eksplisit);
- kegagalan v2 tidak pernah menggagalkan giliran.

Shadow dijalankan minimal 7 hari operasional sebelum `on` dipertimbangkan.
Untuk tes, sampling dapat dipaksa `1.0` dan task ditunggu secara eksplisit.

## 11. Kriteria Penerimaan 7.1

1. **Zero regression.** Dengan `ALFA_LOCAL_FIRST=off` dan
   `ALFA_MEMORY_V2=off`, seluruh tes lama lulus; tidak ada tabel sidecar
   baru (`memory_meta`/`memory_revisions`) yang dibuat; perilaku prompt dan
   tool yang diuji identik dengan 7.0.
2. **Strict egress.** Tes hermetik yang memonitor socket/klien provider
   membuktikan `strict` tidak memanggil Gemini/OpenAI/Anthropic untuk otak,
   embedding, refleksi, dan ekstraksi graf. Bila Ollama tidak ada, strict
   gagal dengan pesan jelas, bukan fallback cloud.
3. **Prefer fallback tercatat.** `prefer` boleh memakai cloud, tetapi
   menghasilkan log `cloud_fallback` satu kali per proses per jenis, tanpa
   isi prompt.
4. **Recall terukur.** Pada fixture 40 query berlabel, MRR@5 Memory v2
   **≥ 0.75**, tidak lebih rendah dari legacy, dan menargetkan **+10%**
   dibanding legacy; tidak ada query yang kehilangan lebih dari 1 item
   relevan. Fixture disimpan di `tests/fixtures/memory_v2/` (sintetis,
   tanpa data produksi).
5. **Budget.** Recall tidak pernah mengembalikan lebih dari
   `ALFA_MEMORY_RECALL_ITEMS` item atau `ALFA_MEMORY_RECALL_TOKENS` token
   (hard cap 1.5×), dan hasil deterministik untuk input yang sama.
6. **Isolasi user.** Tidak ada item `user_id` lain yang bocor pada tes
   multi-user, termasuk saat `query` kosong dan pinned.
7. **Revisi.** Update fakta yang sama menghasilkan satu baris
   `memory_revisions`; update dengan isi identik tidak menambah revisi.
8. **Backfill idempoten.** Dijalankan dua kali: jumlah baris sidecar sama,
   tabel lama tidak berubah, `PRAGMA integrity_check` = `ok`.
9. **Latensi.** p95 `recall` ≤ 150 ms pada 10 ribu chunk + 1 ribu fakta di
   mesin referensi (4 core, 11 GB RAM); `off` tidak menambah latensi
   (0 ms) karena jalur lama tidak berubah.
10. **Doctor.** `alfa doctor` menampilkan mode local-first, mode Memory v2,
    backend embedding, status Ollama (reachable/unreachable), jumlah fakta/
    chunk/revisi, dan batas cakupan strict — tanpa secret.
11. **CLI.** `alfa memory status --json` dan `alfa memory backfill --dry-run`
    berfungsi di DB kosong maupun DB berisi.
12. **Dokumentasi.** `mkdocs build --strict`, `scripts/build_docs.py --check`,
    `ruff`, `mypy`, dan seluruh gate CI hijau.
13. **Tidak menyentuh WhatsApp.** Tidak ada perubahan pada `wa-sheets-bot`,
    `.wwebjs_auth/`, atau sesi WhatsApp selama pengembangan dan deploy.

## 12. Performance Budget

| Operasi | Target | Catatan |
|---|---|---|
| `import alfa.memory.api` | ≤ 250 ms | Baseline `alfa.memory` ± 200 ms karena `numpy`; API tidak menambah > 50 ms. Lazy `__init__` memori ditunda ke 7.2 |
| `recall` p95 (10k chunk, 1k fakta) | ≤ 150 ms | Dengan `sqlite-vss`; brute-force non-768 target ≤ 400 ms dan diukur terpisah |
| `remember` | < 20 ms | Satu upsert + satu insert revisi |
| Backfill 1.5k baris | < 2 s | Batch 200 |
| Backfill 100k baris | < 5 menit | WAL, batch, tanpa lock panjang |
| Embedding subword 1k char | < 5 ms | CPU |
| Embedding fastembed (setelah load) | < 20 ms | Model di-cache |
| Embedding Ollama lokal | < 200 ms | Tergantung model/host |
| Overhead shadow (user-facing) | 0 ms | Task latar, sampling 10%; CPU/DB tetap terpakai |
| Context injection default | 1.200 token | Maks 1.800 token (hard cap) |

Angka ini adalah **budget**, bukan jaminan universal. Hasil benchmark
disimpan di `docs/BENCHMARK.md` atau laporan terpisah dengan spesifikasi host.

## 13. Urutan PR

| PR | Isi | Risiko | Kill switch |
|---|---|---|---|
| M0 | `alfa/core/local_first.py`, env docs, doctor read-only, tes policy | Rendah | `ALFA_LOCAL_FIRST=off` |
| M1 | `alfa/memory/schema.py`, `memory_meta`, `memory_revisions`, backfill CLI | Rendah | Tidak dipanggil runtime |
| M2 | `alfa/memory/api.py` + ranker + shadow logging | Sedang | `ALFA_MEMORY_V2=off` |
| M3 | Integrasi `turn_executor`/`context_builder` + reflection revisions | Sedang-tinggi | `ALFA_MEMORY_V2=off` |
| M4 | Embedding Ollama/cache + strict egress guard (brain/adapter/graph) | Tinggi | `ALFA_LOCAL_FIRST=off` |
| M5 | `alfa memory` CLI, doctor, docs, benchmark, fixture | Rendah | — |
| M6 | (Opsional, 7.1.x) default `shadow` setelah 7 hari log bersih; bukan blocker 7.1.0 | Rendah | `ALFA_MEMORY_V2=off` |

Urutan ini menjaga perubahan berisiko tinggi (M4) di akhir, setelah policy
dan API terbukti. Setiap PR harus lolos gate CI dan tidak menyentuh layanan
WhatsApp.

## 14. Risiko dan Mitigasi

| Risiko | Dampak | Mitigasi |
|---|---|---|
| Ranking v2 menurunkan recall | Jawaban kehilangan fakta penting | Shadow 7 hari, fixture MRR, kill switch, pinned |
| Budget terlalu ketat | Konteks terpotong | Default 1.200 token, hard cap 1.5×, item max 700 char |
| Model lokal lemah (tool calling/JSON) | Refleksi/graf gagal | `prefer` default off; strict opt-in; fallback regex; doctor warning |
| Ollama tidak tersedia saat strict | Giliran gagal | Fail closed + pesan jelas; doctor cek reachability; tidak fallback cloud |
| Embedding model mismatch | Hasil tidak kompatibel | `model`/`dimension` sudah ada; skip baris tidak kompatibel; tidak re-embed di 7.1 |
| VSS 768 vs model non-768 | Recall lambat | Brute-force fallback; dokumentasikan; re-embed CLI di 7.2 |
| Graf memanggil Gemini langsung | Egress saat strict | Guard di `_llm.py`; regex fallback |
| Env proses global (dashboard toggle) | Policy bocor antar user | Dokumentasikan sebagai batas 7.1; per-user policy di 7.2 |
| Sidecar drift | Metadata tidak lengkap | Backfill/repair idempoten; `health` melaporkan selisih |
| Memory poisoning via refleksi | Fakta palsu tersimpan | Batas 5 fakta, dedup, redaksi rahasia, revisi, tidak auto-hapus |
| Backfill mengunci DB | Layanan tersendat | Batch, WAL, `--dry-run`, jalankan di jendela sepi |
| Revisi membengkak | DB membesar | Retensi 20/key + 365 hari; prune manual |
| Tool eksternal tetap online | Operator salah paham "offline" | Doctor menyatakan cakupan; dokumentasi honest limits |
| Regresi plugin/kernel | Gate CI gagal | RFC-003 tidak mengubah kontrak plugin; tes boundary tetap |

## 15. Rollback

1. **Runtime:** set `ALFA_MEMORY_V2=off` dan/atau `ALFA_LOCAL_FIRST=off`,
   lalu restart hanya `telegram-ai-bot.service` dan
   `alfa-dashboard.service`. **Jangan** restart `wa-sheets-bot.service`.
2. **Skema:** `memory_meta` dan `memory_revisions` adalah sidecar. Bila tidak
   dipakai, keduanya boleh di-drop tanpa menyentuh tabel lama:
   `DROP TABLE memory_meta; DROP TABLE memory_revisions;`
3. **Backfill:** tidak menulis ulang tabel lama; rollback cukup berhenti
   memakai sidecar.
4. **PR:** setiap PR dapat di-revert independen. M4 (egress guard) adalah
   satu-satunya PR yang menyentuh jalur kritis; revert M4 mengembalikan
   perilaku provider lama.
5. **Data:** sebelum backfill, jalankan `scripts/backup_db.py` dan simpan
   salinan DB. Jangan pernah menghapus `agent_data.db` produksi.

## 16. Keputusan yang Diminta

Mohon persetujuan Fahmi atas lima keputusan berikut sebelum implementasi:

1. **Default 7.1.0:** `ALFA_LOCAL_FIRST=off` dan `ALFA_MEMORY_V2=off`
   (opt-in), dengan `shadow` sebagai langkah berikutnya setelah benchmark.
   Alternatif: langsung `prefer`/`shadow` sebagai default.
2. **Semantik `ALFA_OFFLINE_MODE`:** tetap brain-only (kompatibel) dan
   doctor memberi warning, atau otomatis menjadi `strict` (lebih aman, tetapi
   mengubah perilaku embedding/graf).
3. **Cakupan strict:** hanya otak + embedding + refleksi + graf (rekomendasi),
   atau juga memblokir tool web/integrasi (lebih besar, risiko regresi tinggi).
4. **Dependensi lokal:** tambahkan extra opsional `[local]` berisi
   `fastembed` (rekomendasi), atau tetap mengandalkan `sentence-transformers`
   di `[ml]` dan Ollama.
5. **Retensi revisi:** 20 revisi per `key_topic` + 365 hari (rekomendasi),
   atau tanpa batas sampai prune manual.

## 17. Honest Limits

- **Bukan offline penuh.** Telegram, WhatsApp, Google Drive/Sheets, web
  tools, dan scraping tetap memerlukan jaringan. `strict` hanya menjamin
  jalur otak, embedding, refleksi, dan ekstraksi graf.
- **Kualitas model lokal bervariasi.** `hermes3:latest` atau model Ollama
  lain belum tentu sebaik Gemini untuk tool calling, JSON, dan bahasa
  Indonesia. Refleksi dan ekstraksi graf bisa menghasilkan lebih sedikit
  fakta.
- **Fallback subword bukan embedding semantik sejati.** Ia deterministik
  dan selalu tersedia, tetapi kualitas recall lebih rendah daripada model
  terlatih. Ini fallback, bukan pengganti.
- **`prefer` masih bisa mengirim data ke cloud.** Hanya `strict` yang
  menjamin tidak ada egress untuk jalur yang dicakup.
- **Strict tidak mengunduh model.** Model lokal harus sudah tersedia
  (Ollama pull atau cache fastembed/sentence-transformers); bila tidak,
  backend dilewati dan kualitas recall turun ke subword.
- **Tidak ada enkripsi at-rest baru.** Isi memori tetap mengandalkan
  permission host, SQLite, dan backup terenkripsi yang ada.
- **Tidak ada sinkronisasi lintas perangkat.** Memori tetap lokal di SQLite.
- **Tidak ada jaminan kebenaran.** Revisi dan ranking menjaga jejak, bukan
  membuktikan fakta benar. Konflik antar fakta bisa tetap ada.
- **Policy bersifat proses-global.** Dashboard toggle memengaruhi semua user;
  per-user policy belum ada di 7.1.
- **`alfa.memory` masih eager-import.** `alfa/memory/__init__.py` menarik
  `numpy` (± 200 ms). Lazy init memori ditunda ke 7.2; Memory v2 API tidak
  menjanjikan cold-start di bawah baseline tersebut.
- **Benchmark fixture kecil dan sintetis.** Angka MRR/latensi bukan jaminan
  produksi; hasil nyata harus diukur di host operator.
- **Sidecar bisa drift.** Kode lama yang menulis langsung ke tabel lama tidak
  otomatis memperbarui `memory_meta`; backfill/repair diperlukan.
- **VSS opsional.** Tanpa `sqlite-vss`, recall memakai brute-force; pada
  dataset besar ini bisa lebih lambat dari budget.
- **Tidak mengubah sesi WhatsApp.** Tidak ada bagian RFC ini yang boleh
  menyentuh `wa-sheets-bot`, `.wwebjs_auth/`, atau memicu logout.

## 18. Referensi

- `docs/rfc/RFC-001-kernel-plugin.md`
- `docs/rfc/RFC-002-plugin-api-v1.md`
- `alfa/core/brain/client.py`
- `alfa/core/brain/model_router.py`
- `alfa/bot/pipeline/provider_adapter.py`
- `alfa/bot/turn_executor.py`
- `alfa/bot/pipeline/context_builder.py`
- `alfa/memory/vector.py`
- `alfa/memory/reflection.py`
- `alfa/memory/graph_rag/_db.py`
- `alfa/memory/graph_rag/_llm.py`
- `alfa/memory/graph_rag/consolidation.py`
- `alfa/core/db/memory.py`
- `alfa/core/db/connection.py`
- `alfa/core/cli/doctor.py`
- `alfa/core/config.py`
- `.env.example`
- `docs/PRIVACY.md`, `docs/ARCHITECTURE.md`
