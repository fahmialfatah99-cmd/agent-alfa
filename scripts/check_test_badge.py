#!/usr/bin/env python3
"""Jaga agar badge jumlah tes di README sesuai koleksi pytest.

Mode ``--check`` (default) gagal jika badge atau tabel tidak cocok.
Mode ``--write`` memperbarui README dan menyinkronkan ``docs/about.md``.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"
BADGE_RE = re.compile(r"(Tests-)(\d+)(%20Collected)")
TABLE_RE = re.compile(r"(\| Test \| \*\*)(\d+)( collected\*\*)")
COLLECT_RE = re.compile(r"(\d+) tests collected")


class BadgeFormatError(ValueError):
    """Format badge/tabel README tidak dikenali."""

    def __init__(self) -> None:
        super().__init__("pola badge/tabel tidak ditemukan; periksa format README")


class CollectionParseError(ValueError):
    """Output pytest tidak memuat jumlah tes."""

    def __init__(self) -> None:
        super().__init__("jumlah tes tidak ditemukan di output pytest")


class CollectionRunError(RuntimeError):
    """Perintah pytest --collect-only gagal."""

    def __init__(self, output: str) -> None:
        super().__init__(f"pytest --collect-only gagal:\n{output[-800:]}")


def parse_collected(output: str) -> int:
    match = COLLECT_RE.search(output)
    if not match:
        raise CollectionParseError
    return int(match.group(1))


def collect_count() -> int:
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-o",
            "addopts=",
            "-p",
            "no:libtmux",
            "--collect-only",
            "-q",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    output = proc.stdout + proc.stderr
    if proc.returncode != 0:
        raise CollectionRunError(output)
    return parse_collected(output)


def check_readme(text: str, count: int) -> list[str]:
    problems: list[str] = []
    badge = BADGE_RE.search(text)
    if badge is None:
        problems.append("badge 'Tests-N%20Collected' tidak ditemukan")
    elif int(badge.group(2)) != count:
        problems.append(f"badge={badge.group(2)}, seharusnya {count}")

    table = TABLE_RE.search(text)
    if table is None:
        problems.append("baris tabel '| Test | **N collected** |' tidak ditemukan")
    elif int(table.group(2)) != count:
        problems.append(f"tabel={table.group(2)}, seharusnya {count}")
    return problems


def update_readme(text: str, count: int) -> str:
    if BADGE_RE.search(text) is None or TABLE_RE.search(text) is None:
        raise BadgeFormatError
    text = BADGE_RE.sub(lambda match: f"{match.group(1)}{count}{match.group(3)}", text)
    return TABLE_RE.sub(lambda match: f"{match.group(1)}{count}{match.group(3)}", text)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="cek tanpa mengubah file")
    mode.add_argument("--write", action="store_true", help="perbarui README")
    args = parser.parse_args()

    try:
        count = collect_count()
    except (RuntimeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    text = README.read_text(encoding="utf-8")
    if args.write:
        README.write_text(update_readme(text, count), encoding="utf-8")
        subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "build_docs.py")],
            cwd=ROOT,
            check=False,
        )
        print(f"Badge tes diperbarui ke {count}.")
        return 0

    problems = check_readme(text, count)
    if problems:
        for problem in problems:
            print(f"ERROR: {problem}", file=sys.stderr)
        print("Jalankan: python scripts/check_test_badge.py --write", file=sys.stderr)
        return 1

    print(f"Badge tes sinkron: {count}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
