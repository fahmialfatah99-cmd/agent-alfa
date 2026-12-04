"""Subcommand ``alfa memory`` (status, backfill, recall, prune).

Hanya dijalankan eksplisit oleh operator. Tidak ada jalur runtime yang
memanggil modul ini, sehingga perilaku 7.0 tidak berubah.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from dataclasses import asdict
from typing import Any

from alfa.memory.api import RecallResult, recall
from alfa.memory.backfill import BackfillReport, backfill_memory
from alfa.memory.prune import PruneReport, prune_revisions
from alfa.memory.schema import memory_status

_MEMORY_ERR = (
    ImportError,
    KeyError,
    OSError,
    RuntimeError,
    sqlite3.Error,
    TypeError,
    ValueError,
)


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


def _print_recall(result: RecallResult, user_id: int, query: str) -> None:
    print("Recall Memory v2")
    print(f"User        : {user_id}")
    print(f"Query       : {query}")
    print(f"Mode        : {result.mode}")
    print(
        f"Kandidat    : {result.candidates}; item={len(result.items)}; "
        f"token~{result.token_estimate}; latensi={result.latency_ms} ms; "
        f"degraded={'ya' if result.degraded else 'tidak'}"
    )
    if not result.items:
        print("Tidak ada item yang cocok.")
        return
    for index, item in enumerate(result.items, start=1):
        reasons = ", ".join(item.reasons) if item.reasons else "-"
        print(
            f"{index}. [{item.source}] skor={item.score:.4f} "
            f"{item.title} ({item.category})"
        )
        for line in item.text.splitlines() or [""]:
            print(f"   {line}")
        print(f"   alasan: {reasons}; sensitivitas: {item.sensitivity}")


def _print_prune(report: PruneReport) -> None:
    header = "Prune Memory v2"
    if report.dry_run:
        header += " (dry-run, tidak menulis)"
    print(header)
    print(f"DB          : {report.db_path}")
    if not report.schema:
        print("Skema       : belum ada (tidak ada yang dipangkas)")
        return
    print(f"Retensi     : keep={report.keep}/key, days={report.days}")
    print(
        f"Revisi      : {report.revisions_before} -> {report.revisions_after} "
        f"(hapus {report.deleted}: kedaluwarsa={report.expired}, "
        f"berlebih={report.overflow})"
    )
    print(f"Durasi      : {report.duration_ms} ms")


def _run_recall(args: argparse.Namespace) -> int:
    result = recall(
        int(args.user_id),
        str(args.query),
        limit=args.limit,
        token_budget=args.tokens,
        categories=args.category,
        include_archived=bool(args.include_archived),
    )
    if bool(getattr(args, "json", False)):
        payload = {
            "user_id": int(args.user_id),
            "query": str(args.query),
            **asdict(result),
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        _print_recall(result, int(args.user_id), str(args.query))
    return 0


def _run_prune(args: argparse.Namespace) -> int:
    report = prune_revisions(
        dry_run=bool(getattr(args, "dry_run", False)),
        keep=getattr(args, "keep", None),
        days=getattr(args, "days", None),
    )
    if bool(getattr(args, "json", False)):
        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
    else:
        _print_prune(report)
    return 0


def run_memory(args: argparse.Namespace) -> int:
    """Jalankan subcommand ``alfa memory``; return kode keluar."""
    command = getattr(args, "memory_command", None)

    try:
        if command == "status":
            payload = memory_status()
            if bool(getattr(args, "json", False)):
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
            if bool(getattr(args, "json", False)):
                print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
            else:
                _print_backfill(report)
            return 0

        if command == "recall":
            return _run_recall(args)

        if command == "prune":
            return _run_prune(args)
    except _MEMORY_ERR as exc:
        print(f"Gagal menjalankan 'alfa memory {command}': {exc}")
        return 1

    print("Gunakan: alfa memory status|backfill|recall|prune")
    return 2
