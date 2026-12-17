"""
Level 5+ Adaptive Hardware & Thermal Governor for ALFA OS.

Monitors physical host metrics (CPU load, RAM, Swap, CPU Thermal sensors on Linux)
and dynamically governs background cognitive tasks (Dreaming, Indexing, Synthesis)
while enforcing strict quarantine protection for critical services (wa-sheets-bot).
"""

from __future__ import annotations

import glob
import logging
import os
from typing import Any

import psutil

try:
    import alfa_accel

    _HAS_RUST_ACCEL = getattr(alfa_accel, "is_rust_accelerated", lambda: False)()
except ImportError:
    _HAS_RUST_ACCEL = False


def is_governor_rust_accelerated() -> bool:
    """Check if Hardware Governor telemetry is running with native Rust acceleration."""
    return bool(_HAS_RUST_ACCEL)


logger = logging.getLogger("ApexGovernor")

# HARD QUARANTINE RULE (AGENTS.md): Never restart, stop, or touch WhatsApp QR session service.
IMMUTABLE_PROTECTED_SERVICES: frozenset[str] = frozenset({
    "wa-sheets-bot.service",
    "wa-sheets-bot",
})


_GOV_ERRORS = (psutil.Error, OSError, RuntimeError, ValueError, AttributeError)


def read_cpu_temperature_celsius() -> float | None:
    """Read physical CPU temperature; return None when no sensor is available."""
    if _HAS_RUST_ACCEL:
        try:
            telemetry = alfa_accel.read_host_hardware_telemetry()
            if telemetry is not None:
                _, _, _, rust_temp = telemetry
                if 15.0 <= rust_temp <= 115.0:
                    return float(rust_temp)
        except _GOV_ERRORS as e:
            logger.debug(f"Rust telemetry temperature fallback: {e}")

    try:
        if hasattr(psutil, "sensors_temperatures"):
            temps = psutil.sensors_temperatures() or {}
            for name in ("coretemp", "k10temp", "acpitz", "pch_skylake"):
                if name in temps and temps[name]:
                    vals = [t.current for t in temps[name] if t.current and t.current > 0]
                    if vals:
                        return round(float(max(vals)), 1)
    except _GOV_ERRORS:
        pass

    # Fallback: direct Linux sysfs thermal_zone reading
    max_temp = 0.0
    try:
        for path in glob.glob("/sys/class/thermal/thermal_zone*/temp"):
            try:
                with open(path, encoding="utf-8") as f:
                    raw = f.read().strip()
                if raw.isdigit():
                    val = int(raw) / 1000.0
                    if 15.0 < val < 115.0 and val > max_temp:
                        max_temp = val
            except OSError:
                continue
    except _GOV_ERRORS:
        pass

    return round(max_temp, 1) if max_temp > 0 else None


def get_hardware_governor_state() -> dict[str, Any]:
    """
    Evaluate real-time host hardware telemetry and determine the active Apex Governor Mode:
    - APEX_TURBO: Low load & cool temperature -> full background dreaming & synthesis allowed.
    - BALANCED: Moderate load -> prioritize interactive turns, throttle heavy background jobs.
    - THERMAL_PROTECTION: High CPU/temp or low RAM -> suspend background tasks immediately.
    """
    cpu_pct: float | None = None
    ram_used_pct: float | None = None
    ram_avail_mb: float | None = None
    temp_c: float | None = None
    swap_used_pct: float | None = None
    load_1m: float | None = None
    load_5m: float | None = None

    if _HAS_RUST_ACCEL:
        try:
            telemetry = alfa_accel.read_host_hardware_telemetry()
            if telemetry is not None:
                cpu_pct, ram_used_pct, ram_avail_mb, temp_c = telemetry
        except _GOV_ERRORS as e:
            logger.debug(f"Rust hardware telemetry fallback: {e}")
            cpu_pct = None
            ram_used_pct = None
            ram_avail_mb = None
            temp_c = None

    if cpu_pct is None:
        try:
            cpu_pct = psutil.cpu_percent(interval=0.05)
        except _GOV_ERRORS:
            cpu_pct = None

    if ram_used_pct is None or ram_avail_mb is None:
        try:
            vm = psutil.virtual_memory()
            ram_used_pct = vm.percent
            ram_avail_mb = round(vm.available / (1024 * 1024), 1)
        except _GOV_ERRORS:
            ram_used_pct = None
            ram_avail_mb = None

    try:
        sw = psutil.swap_memory()
        swap_used_pct = sw.percent
    except _GOV_ERRORS:
        swap_used_pct = None

    if temp_c is None:
        temp_c = read_cpu_temperature_celsius()
    try:
        load_1m, load_5m, _ = os.getloadavg()
    except (AttributeError, OSError):
        load_1m = None
        load_5m = None

    # Fail-closed: jangan mengarang telemetri. Bila data minimum tidak lengkap,
    # tahan background jobs dan laporkan mode UNKNOWN.
    if (
        cpu_pct is None
        or temp_c is None
        or ram_used_pct is None
        or ram_avail_mb is None
    ):
        mode = "UNKNOWN"
        allow_dreaming = False
        allow_heavy_synthesis = False
        recommendation = (
            "Telemetri hardware tidak lengkap; background dreaming/synthesis ditahan. "
            "Tidak ada nilai sensor yang difabrikasi."
        )
    elif temp_c >= 78.0 or cpu_pct >= 80.0 or ram_avail_mb < 450:
        mode = "THERMAL_PROTECTION"
        allow_dreaming = False
        allow_heavy_synthesis = False
        recommendation = "Suhu/Beban tinggi: Background Dreaming ditunda, prioritas 100% pada respons interaktif."
    elif temp_c >= 65.0 or cpu_pct >= 45.0 or ram_avail_mb < 900:
        mode = "BALANCED"
        allow_dreaming = True
        allow_heavy_synthesis = True
        recommendation = "Kondisi seimbang: Eksekusi normal dengan pembatasan antrean background."
    else:
        mode = "APEX_TURBO"
        allow_dreaming = True
        allow_heavy_synthesis = True
        recommendation = "Kondisi optimal & dingin: Offline Dreaming Compiler dan Neuro-Symbolic Prover aktif penuh."

    status = "success" if mode != "UNKNOWN" else "degraded"
    return {
        "status": status,
        "governor_mode": mode,
        "cpu_percent": round(cpu_pct, 1) if cpu_pct is not None else None,
        "cpu_temp_celsius": temp_c,
        "ram_used_percent": round(ram_used_pct, 1) if ram_used_pct is not None else None,
        "ram_available_mb": ram_avail_mb,
        "swap_used_percent": round(swap_used_pct, 1) if swap_used_pct is not None else None,
        "load_avg_1m": round(load_1m, 2) if load_1m is not None else None,
        "load_avg_5m": round(load_5m, 2) if load_5m is not None else None,
        "allow_dreaming": allow_dreaming,
        "allow_heavy_synthesis": allow_heavy_synthesis,
        "protected_services": list(IMMUTABLE_PROTECTED_SERVICES),
        "recommendation": recommendation,
    }


def is_service_quarantined(service_name: str) -> bool:
    """Check if a service is strictly protected from automated restart/stop actions."""
    norm = (service_name or "").strip().lower()
    return any(p in norm for p in IMMUTABLE_PROTECTED_SERVICES)
