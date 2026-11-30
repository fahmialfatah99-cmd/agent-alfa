#!/usr/bin/env python3
"""Gate eksekusi shell: setiap ``shell=True`` wajib berjustifikasi.

Kebijakan ALFA: eksekusi lewat shell hanya boleh untuk perintah internal yang
statis, allowlist, atau argumen yang sudah divalidasi ketat. Setiap pemakaian
harus diberi anotasi ``# nosec B602 - <alasan>`` pada baris yang sama, dan
jumlah totalnya tidak boleh bertambah tanpa review.

Jalankan: ``python scripts/check_shell_true.py``
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCAN_DIR = ROOT / "alfa"
#: Budget saat gate dibuat (2026-11-30). Turunkan saat migrasi ke argumen list.
BASELINE = 40
_SHELL_TRUE = re.compile(r"\bshell\s*=\s*True\b")
_JUSTIFICATION = "nosec B602"


def scan(root: Path = SCAN_DIR) -> tuple[int, list[str]]:
    """Return (jumlah shell=True, daftar pelanggaran)."""
    total = 0
    offenders: list[str] = []
    for path in sorted(root.rglob("*.py")):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError) as exc:
            offenders.append(f"{path}: tidak bisa dibaca ({exc})")
            continue
        for lineno, line in enumerate(lines, 1):
            if not _SHELL_TRUE.search(line):
                continue
            total += 1
            if _JUSTIFICATION not in line:
                offenders.append(
                    f"{path.relative_to(ROOT)}:{lineno}: shell=True tanpa "
                    f"'{_JUSTIFICATION} - <alasan>'"
                )
    return total, offenders


def main() -> int:
    total, offenders = scan()
    if offenders:
        print("Gate shell=True GAGAL:")
        for item in offenders:
            print(f"  - {item}")
        print(
            "\nTambahkan anotasi '# nosec B602 - <alasan>' pada baris yang sama, "
            "atau ubah ke argumen list tanpa shell."
        )
        return 1
    if total > BASELINE:
        print(
            f"Gate shell=True GAGAL: {total} pemakaian > baseline {BASELINE}. "
            "Review dan turunkan pemakaian sebelum menaikkan baseline."
        )
        return 1
    print(f"Gate shell=True OK: {total}/{BASELINE} pemakaian, semua berjustifikasi.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
