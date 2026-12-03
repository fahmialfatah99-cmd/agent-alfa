"""Subcommand ``alfa memory`` (M1: status dan backfill).

Hanya dijalankan eksplisit oleh operator. Tidak ada jalur runtime yang
memanggil modul ini, sehingga perilaku 7.0 tidak berubah.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from typing import Any

from alfa.memory.backfill import BackfillReport, backfill_memory
from alfa.memory.schema import memory_status

_MEMORY_ERR = (sqlite3.Error, OSError, ValueError, TypeError)


def _print_status(payload: dict[str, Any]) -> None:
    mode = str(payload["memory_v2"])
    schema = "ada" if payload["schema"] else "belum ada"
    print("ALFA Memory v2")
    print(f"DB          : {payload['db_path']}")
    print(f"Mode        : {mode}")
    print(f"Skema       : {schema}")
    for table in payload["source_tables"]:
        source = int(payload["source_tables"][table])
        meta = int(payload["meta_by_table"][table]) if payload["schema"] else 0
        orphans = int(payload["orphans"][table])
        print(f"{table:<28}: {source} baris (meta {meta}, orphan {orphans})")
    print(f"Revisi      : {payload['revision_rows']}")


def _print_backfill(report: BackfillReport) -> None:
    header = "Backfill Memory v2"
    if report.dry_run:
        header += " (dry-run, tidak menulis)"
    print(header)
    for table in report.tables:
        if table.missing_table:
            print(f"{table.source_table:<28}: tabel belum ada")
            continue
        print(
            f"{table.source_table:<28}: scan={table.scanned} "
            f"insert={table.inserted} existing={table.existing} "
            f"last_id={table.last_id} repair={table.repaired}"
        )
    print(
        f"Total: insert={report.inserted} repair={report.repaired} "
        f"{report.duration_ms} ms"
    )
    if report.integrity is not None:
        print(f"Integritas  : {report.integrity}")
    unchanged = report.before_counts == report.after_counts
    print(f"Tabel lama  : {'tidak berubah' if unchanged else 'BERUBAH'}")


def run_memory(args: argparse.Namespace) -> int:
    """Jalankan subcommand ``alfa memory``; return kode keluar."""
    command = getattr(args, "memory_command", None)
    json_output = bool(getattr(args, "json", False))

    try:
        if command == "status":
            payload = memory_status()
            if json_output:
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                _print_status(payload)
            return 0

        if command == "backfill":
            report = backfill_memory(
                dry_run=bool(getattr(args, "dry_run", False)),
                limit=getattr(args, "limit", None),
                resume=bool(getattr(args, "resume", False)),
                repair=bool(getattr(args, "repair", False)),
                batch=getattr(args, "batch", None),
            )
            if json_output:
                print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
            else:
                _print_backfill(report)
            return 0
    except _MEMORY_ERR as exc:
        print(f"Gagal menjalankan 'alfa memory {command}': {exc}")
        return 1

    print("Gunakan: alfa memory status|backfill")
    return 2
