"""Pemeriksaan kesehatan instalasi ALFA (``alfa doctor``).

Modul ini hanya memakai stdlib agar tetap bisa dijalankan ketika dependensi
opsional belum terpasang. Tidak ada nilai secret yang pernah dicetak.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import socket
import sqlite3
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

Status = Literal["pass", "warn", "fail"]

_SECRET_KEYS = ("TELEGRAM_BOT_TOKEN", "GEMINI_API_KEY", "DASHBOARD_AUTH_TOKEN")
_OPTIONAL_MODULES = (
    "fastapi",
    "uvicorn",
    "telegram",
    "discord",
    "pydantic",
    "numpy",
    "alfa_accel",
)
_PORTS = (8080, 3000)
_LEGACY_PLUGIN_EXCLUDES = frozenset({"__init__.py", "runner.py"})
_EMBED_BACKENDS = frozenset(
    {
        "auto",
        "ollama",
        "fastembed",
        "sentence-transformers",
        "gemini",
        "subword",
    }
)
_DEFAULT_OLLAMA_URL = "http://localhost:11434"


@dataclass(frozen=True)
class Check:
    """Satu hasil pemeriksaan."""

    name: str
    status: Status
    detail: str


def _make(name: str, status: Status, detail: str) -> Check:
    return Check(name=name, status=status, detail=detail)


def check_python(version_info: Sequence[int] | None = None) -> Check:
    info = tuple(version_info or sys.version_info[:3])
    version = ".".join(str(part) for part in info[:3])
    if info >= (3, 12):
        return _make("Python", "pass", f"{version} (>=3.12)")
    return _make("Python", "fail", f"{version} < 3.12")


def check_package() -> Check:
    try:
        import alfa
    except (ImportError, AttributeError, ValueError) as exc:
        return _make("Paket alfa", "fail", f"gagal diimpor: {exc}")
    version = getattr(alfa, "__version__", "unknown")
    return _make("Paket alfa", "pass", f"versi {version}")


def check_database(db_path: Path | None = None) -> Check:
    raw_path = db_path if db_path is not None else os.getenv("ALFA_DB_PATH")
    path = Path(raw_path or "agent_data.db").expanduser()
    if not path.exists():
        return _make("Database", "warn", f"{path} belum ada (dibuat saat pertama jalan)")
    if not os.access(path, os.W_OK):
        return _make("Database", "fail", f"{path} tidak bisa ditulis")
    try:
        with sqlite3.connect(path) as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table'"
            ).fetchone()
    except (sqlite3.Error, OSError) as exc:
        return _make("Database", "fail", f"{path}: {exc}")
    count = int(row[0]) if row else 0
    return _make("Database", "pass", f"{path} ({count} tabel)")


def check_secrets(path: Path | None = None) -> Check:
    secrets = Path(path or "~/.config/alfa/secrets.env").expanduser()
    if not secrets.exists():
        return _make("Secret", "warn", f"{secrets} tidak ada (pakai env var)")
    mode = secrets.stat().st_mode & 0o777
    if mode & 0o077:
        return _make("Secret", "warn", f"{secrets} mode {oct(mode)}; sebaiknya 600")
    try:
        lines = secrets.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        return _make("Secret", "fail", f"tidak bisa dibaca: {exc}")
    count = sum(
        1
        for line in lines
        if line.strip() and not line.lstrip().startswith("#") and "=" in line
    )
    return _make("Secret", "pass", f"{count} kunci di {secrets} (mode 600)")


def _secret_key_names(path: Path | None = None) -> set[str]:
    """Baca nama kunci dari secrets.env tanpa menyentuh nilainya."""
    secrets = Path(path or "~/.config/alfa/secrets.env").expanduser()
    if not secrets.exists():
        return set()
    try:
        lines = secrets.read_text(encoding="utf-8").splitlines()
    except OSError:
        return set()
    names: set[str] = set()
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            names.add(stripped.split("=", 1)[0].strip())
    return names


def check_env(
    env: Mapping[str, str] | None = None, secret_keys: set[str] | None = None
) -> Check:
    values = env if env is not None else os.environ
    configured = secret_keys or set()
    present = [key for key in _SECRET_KEYS if values.get(key) or key in configured]
    missing = [key for key in _SECRET_KEYS if key not in present]
    if not present:
        return _make("Kunci API", "warn", "tidak ada kunci utama di environment")
    if missing:
        return _make(
            "Kunci API",
            "warn",
            f"terisi: {', '.join(present)}; belum: {', '.join(missing)}",
        )
    return _make("Kunci API", "pass", f"{len(present)} kunci utama terisi")


def check_local_first(env: Mapping[str, str] | None = None) -> Check:
    """Ringkas policy local-first tanpa mengubah jalur runtime."""
    try:
        from alfa.core import local_first
    except (ImportError, AttributeError, ValueError) as exc:
        return _make("Local-first", "warn", f"policy tidak tersedia: {exc}")

    info = local_first.describe(env)
    current = str(info["mode"])
    local_brain = info["local_brain"]
    model = str(local_brain["model"])
    explicit = bool(local_brain["model_explicit"])
    warning = str(info["warning"])

    if current == "strict":
        status: Status = "pass" if explicit else "warn"
        detail = (
            f"mode=strict; model={model}; cloud fallback=dilarang oleh policy; "
            "cakupan=otak/embedding/refleksi/graf "
            "(tool web/integrasi tetap online)"
        )
        if not explicit:
            detail += " (model default; set ALFA_LOCAL_BRAIN_MODEL/OLLAMA_MODEL)"
    elif current == "prefer":
        status = "pass" if explicit else "warn"
        detail = f"mode=prefer; model={model}; cloud fallback=diizinkan (dicatat)"
        if not explicit:
            detail += " (model lokal belum diset; efektif legacy)"
    else:
        status = "warn" if info["offline_mode"] else "pass"
        detail = (
            f"mode=off; {warning}"
            if info["offline_mode"]
            else "mode=off (perilaku lama)"
        )

    if warning and warning not in detail:
        detail += f"; {warning}"
    if warning.startswith("ALFA_LOCAL_FIRST="):
        status = "warn"
    return _make("Local-first", status, detail)


def _embedding_backend(env: Mapping[str, str] | None = None) -> str:
    """Backend embedding efektif; nilai tidak dikenal jatuh ke ``auto``."""
    values = env if env is not None else os.environ
    raw = (
        str(values.get("ALFA_EMBED_BACKEND", "auto") or "auto")
        .strip()
        .lower()
        .replace("_", "-")
    )
    return raw if raw in _EMBED_BACKENDS else "auto"


def _ollama_configured(env: Mapping[str, str] | None = None) -> bool:
    """True bila operator mengonfigurasi otak/embedding lokal secara eksplisit."""
    values = env if env is not None else os.environ
    offline = str(values.get("ALFA_OFFLINE_MODE", "")).strip().lower() in {
        "1",
        "on",
        "true",
    }
    return bool(
        offline
        or str(values.get("ALFA_LOCAL_BRAIN_MODEL", "")).strip()
        or str(values.get("OLLAMA_MODEL", "")).strip()
        or str(values.get("ALFA_OLLAMA_EMBED_MODEL", "")).strip()
        or _embedding_backend(values) == "ollama"
    )


def _ollama_endpoint(env: Mapping[str, str] | None = None) -> tuple[str, int]:
    """Host/port Ollama dari URL otak/embedding; default localhost:11434."""
    values = env if env is not None else os.environ
    raw = (
        str(values.get("ALFA_LOCAL_BRAIN_URL", "")).strip()
        or str(values.get("OLLAMA_BASE_URL", "")).strip()
        or str(values.get("ALFA_OLLAMA_EMBED_URL", "")).strip()
        or _DEFAULT_OLLAMA_URL
    )
    candidate = raw if "://" in raw else f"http://{raw}"
    try:
        parsed = urlsplit(candidate)
        host = parsed.hostname or "localhost"
        port = parsed.port or (443 if parsed.scheme == "https" else 11434)
    except ValueError:
        return "localhost", 11434
    return host, port


def _probe_ollama(host: str, port: int, timeout: float = 0.3) -> bool:
    """Cek TCP ke Ollama tanpa mengirim prompt atau membaca data."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def check_memory_v2(
    env: Mapping[str, str] | None = None,
    db_path: Path | str | None = None,
) -> Check:
    """Ringkas mode Memory v2, backend embedding, Ollama, dan jumlah baris."""
    values = env if env is not None else os.environ
    try:
        from alfa.core import local_first
        from alfa.memory.config import memory_mode
        from alfa.memory.schema import memory_status
    except (ImportError, AttributeError, ValueError) as exc:
        return _make("Memory v2", "warn", f"status tidak tersedia: {exc}")

    mode = memory_mode(values)
    backend = _embedding_backend(values)
    if _ollama_configured(values):
        host, port = _ollama_endpoint(values)
        reachable = _probe_ollama(host, port)
        ollama = (
            f"reachable ({host}:{port})"
            if reachable
            else f"unreachable ({host}:{port})"
        )
    else:
        reachable = True
        ollama = "tidak dikonfigurasi"

    try:
        status = memory_status(
            str(db_path) if db_path is not None else None, env=values
        )
    except (ImportError, OSError, sqlite3.Error, ValueError, TypeError) as exc:
        return _make("Memory v2", "warn", f"status gagal: {type(exc).__name__}")

    sources = status["source_tables"]
    detail = (
        f"mode={mode}; embedding={backend}; ollama={ollama}; "
        f"skema={'ada' if status['schema'] else 'belum ada'}; "
        f"fakta={sources['knowledge_memory']}; "
        f"chunk={sources['vector_knowledge_embeddings']}; "
        f"meta={status['meta_rows']}; revisi={status['revision_rows']}"
    )
    if local_first.mode(values) == "strict":
        detail += (
            "; cakupan strict=otak/embedding/refleksi/graf "
            "(tool web/integrasi tetap online)"
        )

    status_value: Status = "pass"
    if mode != "off" and not status["schema"]:
        status_value = "warn"
        detail += "; jalankan `alfa memory backfill` agar recall v2 aktif"
    if not reachable and _ollama_configured(values):
        status_value = "warn"
    return _make("Memory v2", status_value, detail)


def check_optional_modules() -> Check:
    missing: list[str] = []
    for module in _OPTIONAL_MODULES:
        try:
            if importlib.util.find_spec(module) is None:
                missing.append(module)
        except (ImportError, AttributeError, ValueError):
            missing.append(module)
    if missing:
        return _make("Dependensi", "warn", f"belum terpasang: {', '.join(missing)}")
    return _make("Dependensi", "pass", f"{len(_OPTIONAL_MODULES)} modul inti tersedia")


def check_port(port: int, host: str = "127.0.0.1", timeout: float = 0.3) -> Check:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            pass
    except OSError:
        return _make(f"Port {port}", "warn", f"{host}:{port} tidak terbuka")
    return _make(f"Port {port}", "pass", f"{host}:{port} terbuka")


def check_disk(root: Path | None = None) -> Check:
    target = Path(root or ".").resolve()
    try:
        free = shutil.disk_usage(target).free
    except OSError as exc:
        return _make("Disk", "fail", f"tidak bisa dibaca: {exc}")
    free_gb = free / (1024**3)
    status: Status = "pass" if free_gb >= 1 else "warn"
    return _make("Disk", status, f"{free_gb:.1f} GiB bebas di {target}")


def check_config_packs() -> Check:
    try:
        from importlib.resources import files

        base = files("alfa.config.packs")
        names = sorted(p.name for p in base.iterdir() if p.name.endswith(".json"))
    except (ImportError, OSError, AttributeError) as exc:
        return _make("Config pack", "fail", f"tidak bisa dibaca: {exc}")
    if not names:
        return _make("Config pack", "fail", "tidak ada pack JSON")
    return _make("Config pack", "pass", f"{len(names)} pack: {', '.join(names)}")


def _count_legacy_plugins(directory: Path | None = None) -> int:
    """Hitung file plugin lama tanpa mengimpornya (read-only)."""
    target = directory or (Path(__file__).resolve().parents[3] / "plugins")
    try:
        return sum(
            1
            for path in target.glob("*.py")
            if path.name not in _LEGACY_PLUGIN_EXCLUDES
            and not path.name.startswith("_")
        )
    except OSError:
        return 0


def check_plugins(
    registry: Any | None = None,
    plugin_dir: Path | None = None,
) -> Check:
    """Ringkas plugin kernel/legacy tanpa memulai plugin atau mencetak secret.

    Saat ``ALFA_KERNEL_PLUGINS=0`` (default), registry kernel tidak diaktifkan
    dan hanya jumlah file plugin legacy yang dilaporkan. Saat aktif, doctor
    melakukan discovery entry point (tanpa ``start``) lalu merangkum state dan
    health yang sudah tercatat.
    """
    try:
        from alfa.kernel import PLUGIN_API_VERSION
        from alfa.kernel.plugins import PluginRegistry, kernel_plugins_enabled
    except (ImportError, AttributeError, ValueError) as exc:
        return _make("Plugin", "warn", f"kernel plugin tidak tersedia: {exc}")

    legacy = _count_legacy_plugins(plugin_dir)
    if not kernel_plugins_enabled():
        return _make(
            "Plugin",
            "pass",
            f"API v{PLUGIN_API_VERSION}; registry kernel nonaktif "
            f"(ALFA_KERNEL_PLUGINS=0); {legacy} plugin legacy terdeteksi",
        )

    active = registry if registry is not None else PluginRegistry()
    try:
        active.discover_entry_points()
    except (
        ImportError,
        AttributeError,
        OSError,
        RuntimeError,
        TypeError,
        ValueError,
    ) as exc:
        return _make("Plugin", "warn", f"discovery gagal: {type(exc).__name__}")

    snapshot = active.snapshot()
    states: dict[str, int] = {}
    healths: dict[str, int] = {}
    for item in snapshot:
        state = str(item.get("state") or "unknown")
        states[state] = states.get(state, 0) + 1
        health = str(item.get("health") or "belum-dicek")
        healths[health] = healths.get(health, 0) + 1
    failed = states.get("failed", 0)
    state_text = ", ".join(f"{key}={value}" for key, value in sorted(states.items()))
    health_text = ", ".join(
        f"{key}={value}" for key, value in sorted(healths.items())
    )
    return _make(
        "Plugin",
        "warn" if failed else "pass",
        f"{len(snapshot)} plugin entry point + {legacy} legacy, "
        f"API v{PLUGIN_API_VERSION}; state: {state_text or 'kosong'}; "
        f"health: {health_text or 'kosong'}",
    )


def collect_checks(
    root: Path | None = None, env: Mapping[str, str] | None = None
) -> list[Check]:
    """Jalankan semua pemeriksaan tanpa efek samping."""
    database = root / "agent_data.db" if root is not None else None
    return [
        check_python(),
        check_package(),
        check_database(database),
        check_secrets(),
        check_env(env, _secret_key_names()),
        check_local_first(env),
        check_memory_v2(env, database),
        check_optional_modules(),
        check_config_packs(),
        check_plugins(),
        check_disk(root),
        *(check_port(port) for port in _PORTS),
    ]


def run_doctor(
    json_output: bool = False,
    root: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> int:
    """Cetak hasil pemeriksaan; return 1 jika ada status ``fail``."""
    checks = collect_checks(root=root, env=env)
    failed = [check for check in checks if check.status == "fail"]
    warned = [check for check in checks if check.status == "warn"]
    passed = len(checks) - len(failed) - len(warned)

    if json_output:
        payload = {
            "checks": [asdict(check) for check in checks],
            "summary": {
                "pass": passed,
                "warn": len(warned),
                "fail": len(failed),
            },
        }
        print(json.dumps(payload, ensure_ascii=False))
    else:
        print("ALFA Doctor")
        for check in checks:
            print(f"[{check.status.upper():4}] {check.name}: {check.detail}")
        print(f"\nRingkasan: {passed} pass, {len(warned)} warn, {len(failed)} fail")

    return 1 if failed else 0
