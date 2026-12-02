#!/usr/bin/env python3
"""Gate budget impor kernel ALFA (A0, RFC-002).

Menjalankan probe di subprocess bersih, lalu gagal jika modul terlarang ikut
dimuat atau waktu impor melewati batas. Modul terlarang adalah kapabilitas
yang tidak boleh dibawa oleh kernel: bot, tools, dashboard, swarm, memory,
mcp, telegram, dan requests.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN_MODULES = (
    "telegram",
    "requests",
    "alfa.core.cli",
    "alfa.bot",
    "alfa.tools",
    "alfa.dashboard",
    "alfa.swarm",
    "alfa.mcp",
    "alfa.memory",
)


class ProbeRunError(RuntimeError):
    """Probe impor gagal dijalankan."""

    def __init__(self, stderr: str) -> None:
        super().__init__(stderr[-800:] or "probe impor gagal")


class ProbeOutputError(RuntimeError):
    """Probe tidak menghasilkan output JSON."""

    def __init__(self) -> None:
        super().__init__("probe tidak menghasilkan output")


def evaluate(elapsed_ms: float, loaded: set[str], max_ms: float) -> list[str]:
    """Kembalikan daftar pelanggaran budget; kosong berarti lulus."""
    problems = [
        f"modul terlarang dimuat: {name}"
        for name in FORBIDDEN_MODULES
        if name in loaded
    ]
    if elapsed_ms > max_ms:
        problems.append(
            f"import {elapsed_ms:.1f} ms melebihi batas {max_ms:.1f} ms"
        )
    return problems


def run_probe(module: str, timeout: float = 60.0) -> dict[str, Any]:
    """Impor ``module`` di subprocess bersih dan kembalikan hasil probe."""
    module_repr = json.dumps(module)
    names_repr = json.dumps(list(FORBIDDEN_MODULES))
    probe = (
        "import json, sys, time\n"
        "start = time.perf_counter()\n"
        f"import {module}\n"
        "elapsed_ms = (time.perf_counter() - start) * 1000\n"
        f"names = {names_repr}\n"
        "loaded = sorted(name for name in names if name in sys.modules)\n"
        "print(json.dumps({"
        f"'module': {module_repr}, "
        "'elapsed_ms': elapsed_ms, "
        "'forbidden': loaded, "
        "'modules': len(sys.modules)"
        "}))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        raise ProbeRunError(proc.stderr)
    lines = [line for line in proc.stdout.strip().splitlines() if line.strip()]
    if not lines:
        raise ProbeOutputError
    return cast(dict[str, Any], json.loads(lines[-1]))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--module",
        default="alfa.core",
        help="Modul yang diuji (default: alfa.core)",
    )
    parser.add_argument(
        "--max-ms",
        type=float,
        default=1000.0,
        help="Batas waktu impor dalam milidetik (default: 1000)",
    )
    parser.add_argument(
        "--json", action="store_true", help="Cetak hasil dalam format JSON"
    )
    args = parser.parse_args()

    try:
        result = run_probe(args.module)
    except (RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    elapsed = float(result["elapsed_ms"])
    loaded = set(result["forbidden"])
    problems = evaluate(elapsed, loaded, args.max_ms)
    payload = {
        "module": result["module"],
        "elapsed_ms": round(elapsed, 1),
        "modules": result["modules"],
        "forbidden": sorted(loaded),
        "max_ms": args.max_ms,
        "ok": not problems,
        "problems": problems,
    }

    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
    elif problems:
        print(f"Import {args.module}: GAGAL ({elapsed:.1f} ms)")
        for problem in problems:
            print(f"  - {problem}")
    else:
        print(
            f"Import {args.module}: OK ({elapsed:.1f} ms, "
            f"{result['modules']} modul)"
        )

    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
