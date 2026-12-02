# Contoh Plugin Hello

Plugin contoh untuk **ALFA Plugin API v1** (RFC-002). Isinya hanya
`manifest`, `start()`, `stop()`, dan `health()` — tanpa jaringan, database,
atau secret.

## Isi

| File | Fungsi |
|---|---|
| `alfa_hello.py` | Implementasi `HelloPlugin` |
| `pyproject.toml` | Metadata paket + entry point `alfa.plugins` |

## Memasang

Dari direktori ini:

```bash
pip install -e .
```

Pastikan `alfa-ai` sudah terpasang di environment yang sama. Setelah itu
entry point `hello = alfa_hello:HelloPlugin` terdaftar di grup
`alfa.plugins`.

## Menjalankan lewat registry

Registry kernel masih di balik feature flag. Saat flag mati, loader lama
tetap menjadi jalur utama.

```bash
export ALFA_KERNEL_PLUGINS=1
alfa doctor
```

`alfa doctor` melakukan discovery entry point (tanpa `start`) dan
menampilkan jumlah plugin, API version, state, serta health yang tercatat.

Untuk lifecycle penuh dari Python:

```python
from alfa.kernel import PluginRegistry
from alfa.kernel.plugins import kernel_plugins_enabled

assert kernel_plugins_enabled()
registry = PluginRegistry()
registry.discover_entry_points()
records = registry.start_all(ctx)  # ctx harus memenuhi PluginContext
print([(record.name, record.state.value) for record in records])
registry.stop_all()
```

## Batas alpha

- Belum ada hot reload atau marketplace plugin.
- Container sandbox belum default-on; plugin berjalan di proses kernel.
- `plugin_api` v1 stabil untuk 7.x; perubahan breaking wajib lewat RFC baru.
- Plugin tidak menerima objek global runtime, koneksi database mentah, atau
  secret. Semua akses lewat `PluginContext`.
