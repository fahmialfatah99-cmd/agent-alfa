"""Benchmark MRR@5 Memory v2 terhadap baseline FTS legacy.

Fixture kecil dan sintetis di ``tests/fixtures/memory_v2/mrr_queries.json``.
Skrip ini tidak pernah memakai DB produksi: default-nya membuat database
sementara di direktori temp dan menghapusnya setelah selesai.

Contoh:
    venv/bin/python scripts/bench_memory_v2.py
    venv/bin/python scripts/bench_memory_v2.py --facts 1000 --chunks 10000 --json
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import sqlite3
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FIXTURE = ROOT / "tests" / "fixtures" / "memory_v2" / "mrr_queries.json"
DEFAULT_NOW = datetime(2026, 12, 4, 12, 0, 0)
_RELEVANT_AT = "2026-12-03 10:00:00"
_OLD_AT = "2024-01-01 10:00:00"
_SOFT_AT = "2024-02-01 10:00:00"
_FILLER_AT = "2024-03-01 10:00:00"


class FixtureError(ValueError):
    """Fixture query tidak valid."""

    def __init__(self, detail: str) -> None:
        super().__init__(f"fixture tidak valid: {detail}")


class FixtureTypeError(TypeError):
    """Tipe data fixture tidak valid."""

    def __init__(self, detail: str) -> None:
        super().__init__(f"fixture tidak valid: {detail}")


def load_fixture(path: Path | str = DEFAULT_FIXTURE) -> dict[str, Any]:
    """Muat dan validasi fixture query berlabel."""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    queries = payload.get("queries")
    if not isinstance(queries, list) or not queries:
        raise FixtureError("daftar 'queries' kosong")  # noqa: TRY003
    seen: set[str] = set()
    for index, item in enumerate(queries, start=1):
        if not isinstance(item, dict):
            raise FixtureTypeError(f"query #{index} bukan objek")  # noqa: TRY003
        query = str(item.get("query") or "").strip()
        relevant = item.get("relevant")
        if not query or not isinstance(relevant, list) or not relevant:
            raise FixtureError(f"query #{index} tidak lengkap")  # noqa: TRY003
        if query in seen:
            raise FixtureError(f"query duplikat: {query}")  # noqa: TRY003
        seen.add(query)
    return payload


@contextmanager
def _temporary_env(**updates: str) -> Iterator[None]:
    """Set env sementara dan kembalikan nilai lama setelah selesai."""
    old = {key: os.environ.get(key) for key in updates}
    os.environ.update(updates)
    try:
        yield
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE knowledge_memory (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            category TEXT DEFAULT 'general',
            key_topic TEXT NOT NULL,
            content TEXT NOT NULL,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, key_topic)
        );
        CREATE TABLE vector_knowledge_embeddings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            doc_title TEXT NOT NULL,
            chunk_index INTEGER NOT NULL,
            chunk_text TEXT NOT NULL,
            embedding_json TEXT NOT NULL,
            category TEXT DEFAULT 'general',
            source_type TEXT DEFAULT 'text',
            char_count INTEGER DEFAULT 0,
            model TEXT DEFAULT 'gemini',
            dimension INTEGER DEFAULT 768,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );
        """
    )


def seed_database(
    path: Path | str,
    fixture: dict[str, Any],
    *,
    facts: int = 0,
    chunks: int = 0,
) -> dict[str, int]:
    """Isi DB sintetis: fakta relevan, distraktor, filler, dan chunk opsional."""
    target = Path(path)
    user_id = int(fixture.get("user_id", 7001))
    queries = list(fixture["queries"])
    target_facts = max(len(queries) * 3, int(facts))
    unit_embedding = "[1.0," + ",".join("0" for _ in range(767)) + "]"

    with sqlite3.connect(target) as conn:
        _create_schema(conn)
        for item in queries:
            query = str(item["query"]).strip()
            content = str(item.get("content") or f"{query} tercatat.")
            category = str(item.get("category") or "general")
            conn.execute(
                "INSERT INTO knowledge_memory "
                "(user_id, category, key_topic, content, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (user_id, category, query, content, _RELEVANT_AT),
            )
            conn.execute(
                "INSERT INTO knowledge_memory "
                "(user_id, category, key_topic, content, updated_at) "
                "VALUES (?, 'general', ?, ?, ?)",
                (
                    user_id,
                    f"catatan {query}",
                    (query + " ") * 10 + "catatan lama panjang tidak relevan",
                    _OLD_AT,
                ),
            )
            first_token = query.split()[0]
            conn.execute(
                "INSERT INTO knowledge_memory "
                "(user_id, category, key_topic, content, updated_at) "
                "VALUES (?, 'general', ?, ?, ?)",
                (
                    user_id,
                    f"jurnal {item.get('id') or query} {first_token}",
                    f"{first_token} muncul di jurnal harian lama",
                    _SOFT_AT,
                ),
            )

        filler = max(0, target_facts - len(queries) * 3)
        for index in range(filler):
            conn.execute(
                "INSERT INTO knowledge_memory "
                "(user_id, category, key_topic, content, updated_at) "
                "VALUES (?, 'general', ?, ?, ?)",
                (
                    user_id,
                    f"arsip umum {index}",
                    f"arsip alpha nomor {index} keterangan tambahan",
                    _FILLER_AT,
                ),
            )

        if chunks > 0:
            conn.executemany(
                "INSERT INTO vector_knowledge_embeddings "
                "(user_id, doc_title, chunk_index, chunk_text, embedding_json, "
                "model, dimension) VALUES (?, ?, ?, ?, ?, ?, 768)",
                (
                    (
                        user_id,
                        f"dokumen {index}",
                        index,
                        f"chunk arsip nomor {index} keterangan tambahan",
                        unit_embedding,
                        "local-subword-bm25",
                    )
                    for index in range(int(chunks))
                ),
            )
        conn.commit()
        total_facts = int(
            conn.execute("SELECT COUNT(*) FROM knowledge_memory").fetchone()[0]
        )
        vss_ready = _populate_vss(conn) if chunks > 0 else False
    return {
        "facts": total_facts,
        "chunks": max(0, int(chunks)),
        "vss": vss_ready,
    }


def _populate_vss(conn: sqlite3.Connection) -> bool:
    """Isi tabel VSS sintetis agar jalur ANN ikut terukur; best-effort."""
    try:
        conn.enable_load_extension(True)
        import sqlite_vss

        sqlite_vss.load(conn)
        conn.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS vector_knowledge_vss "
            "USING vss0(embedding(768))"
        )
        unit_embedding = "[1.0," + ",".join("0" for _ in range(767)) + "]"
        ids = [
            int(row[0])
            for row in conn.execute(
                "SELECT id FROM vector_knowledge_embeddings"
            )
        ]
        conn.executemany(
            "INSERT INTO vector_knowledge_vss(rowid, embedding) VALUES (?, ?)",
            ((source_id, unit_embedding) for source_id in ids),
        )
        conn.commit()
    except (ImportError, AttributeError, OSError, sqlite3.Error):
        return False
    return True


def _mrr(ranks: list[int | None]) -> float:
    if not ranks:
        return 0.0
    return sum(1.0 / rank for rank in ranks if rank) / len(ranks)


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, math.ceil(0.95 * len(ordered)) - 1)
    return ordered[index]


def evaluate(
    path: Path | str,
    fixture: dict[str, Any],
    *,
    limit: int = 5,
    now: datetime = DEFAULT_NOW,
) -> dict[str, Any]:
    """Jalankan 40 query pada legacy FTS dan recall v2; kembalikan metrik."""
    target = str(path)
    with _temporary_env(
        ALFA_DB_PATH=target,
        ALFA_MEMORY_V2="on",
        ALFA_LOCAL_FIRST="off",
    ):
        from alfa.core.db import wa_index
        from alfa.memory import api

        user_id = int(fixture.get("user_id", 7001))
        legacy_ranks: list[int | None] = []
        v2_ranks: list[int | None] = []
        latencies: list[float] = []
        degraded = 0
        wins = ties = losses = 0
        details: list[dict[str, Any]] = []

        # Warm-up: bangun index FTS/VSS dan cache model sebelum mengukur.
        warm_query = str(fixture["queries"][0]["query"]).strip()
        wa_index.search_memories_ranked_sync(user_id, warm_query, limit=limit)
        api.recall(user_id, warm_query, limit=limit, db_path=target, now=now)

        for item in fixture["queries"]:
            query = str(item["query"]).strip()
            relevant = {str(value) for value in item["relevant"]}
            legacy_rows = wa_index.search_memories_ranked_sync(
                user_id, query, limit=limit
            )
            legacy_rank = next(
                (
                    index
                    for index, row in enumerate(legacy_rows, start=1)
                    if str(row.get("key_topic")) in relevant
                ),
                None,
            )
            legacy_ranks.append(legacy_rank)

            started = time.perf_counter()
            result = api.recall(
                user_id, query, limit=limit, db_path=target, now=now
            )
            latencies.append((time.perf_counter() - started) * 1000)
            v2_rank = next(
                (
                    index
                    for index, hit in enumerate(result.items, start=1)
                    if hit.source_table == "knowledge_memory"
                    and hit.title in relevant
                ),
                None,
            )
            v2_ranks.append(v2_rank)
            degraded += int(result.degraded)

            if v2_rank and (legacy_rank is None or v2_rank < legacy_rank):
                wins += 1
            elif legacy_rank and (
                v2_rank is None or legacy_rank < v2_rank
            ):
                losses += 1
            else:
                ties += 1
            details.append(
                {
                    "id": item.get("id"),
                    "query": query,
                    "legacy_rank": legacy_rank,
                    "v2_rank": v2_rank,
                }
            )

        legacy_mrr = _mrr(legacy_ranks)
        v2_mrr = _mrr(v2_ranks)
        delta = (
            ((v2_mrr - legacy_mrr) / legacy_mrr) * 100
            if legacy_mrr > 0
            else 0.0
        )

    return {
        "queries": len(fixture["queries"]),
        "limit": int(limit),
        "legacy_mrr_at_5": round(legacy_mrr, 4),
        "v2_mrr_at_5": round(v2_mrr, 4),
        "delta_pct": round(delta, 1),
        "wins": wins,
        "ties": ties,
        "losses": losses,
        "degraded": degraded,
        "p95_latency_ms": round(_p95(latencies), 2),
        "details": details,
    }


def _human(report: dict[str, Any]) -> str:
    lines = [
        "Benchmark Memory v2 (MRR@5)",
        f"Fixture     : {report['fixture']}",
        f"Query       : {report['queries']}",
        f"Fakta       : {report['facts']}",
        f"Chunk       : {report['chunks']}",
        f"VSS         : {'ya' if report.get('vss') else 'tidak'}",
        f"Legacy MRR  : {report['legacy_mrr_at_5']}",
        f"V2 MRR      : {report['v2_mrr_at_5']} (+{report['delta_pct']}%)",
        f"Win/tie/loss: {report['wins']}/{report['ties']}/{report['losses']}",
        f"Degraded    : {report['degraded']}",
        f"p95 latensi : {report['p95_latency_ms']} ms",
    ]
    if report.get("host"):
        host = report["host"]
        lines.append(
            f"Host        : {host['python']} / {host['platform']} / "
            f"{host['cpu_count']} CPU"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Benchmark MRR@5 Memory v2 vs legacy FTS"
    )
    parser.add_argument(
        "--fixture",
        type=Path,
        default=DEFAULT_FIXTURE,
        help="Path fixture query berlabel",
    )
    parser.add_argument(
        "--facts",
        type=int,
        default=0,
        help="Total fakta sintetis (minimum 3x jumlah query)",
    )
    parser.add_argument(
        "--chunks",
        type=int,
        default=0,
        help="Jumlah chunk dokumen sintetis (embedding nol)",
    )
    parser.add_argument("--limit", type=int, default=5, help="MRR@K (default 5)")
    parser.add_argument(
        "--json", action="store_true", help="Cetak laporan JSON"
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Simpan laporan JSON ke path ini",
    )
    args = parser.parse_args(argv)

    fixture = load_fixture(args.fixture)
    with tempfile.TemporaryDirectory(prefix="alfa-memory-bench-") as tmp:
        path = Path(tmp) / "bench.db"
        counts = seed_database(
            path, fixture, facts=args.facts, chunks=args.chunks
        )
        report = evaluate(path, fixture, limit=args.limit)
        report.update(counts)
        report["fixture"] = str(args.fixture)
        report["host"] = {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "cpu_count": os.cpu_count() or 0,
        }

    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output is not None:
        args.output.write_text(payload + "\n", encoding="utf-8")
    if args.json:
        print(payload)
    else:
        print(_human(report))
        if args.output is not None:
            print(f"Laporan disimpan: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
