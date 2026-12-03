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
            "enforcement penuh menyusul di 7.1"
        )
        if not explicit:
            detail += " (model default; set ALFA_LOCAL_BRAIN_MODEL/OLLAMA_MODEL)"
    elif current == "prefer":
        status = "pass" if explicit else "warn"
        detail = f"mode=prefer; model={model}; cloud fallback=diizinkan"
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
