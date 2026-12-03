"""API Memory v2: facade recall/remember/forget di atas tabel lama.

Tabel lama tetap sumber kebenaran; sidecar ``memory_meta`` dan
``memory_revisions`` hanya menambah status, sensitivitas, importance, pin,
usage, dan riwayat. Modul ini tidak dipanggil runtime sampai M3.
"""

from __future__ import annotations

import json
import logging
import os
import random
import sqlite3
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from alfa.core import local_first
from alfa.memory import config
from alfa.memory.ranker import (
    Candidate,
    ScoredCandidate,
    clamp01,
    importance_for_category,
    lexical_coverage,
    rank,
    text_hash,
    token_estimate,
)
from alfa.memory.schema import (
    SOURCE_TABLES,
    connect_memory_db,
    connect_memory_db_readonly,
    ensure_memory_schema,
    resolve_memory_db_path,
    table_exists,
)

logger = logging.getLogger("Memory.API")

_RETRIEVAL_ERR = (
    ImportError,
    OSError,
    sqlite3.Error,
    ValueError,
    TypeError,
    KeyError,
    RuntimeError,
)
_SHADOW_ERR = _RETRIEVAL_ERR
_MAX_TEXT = 700
_SENSITIVITIES = frozenset({"normal", "personal", "sensitive"})


class EmptyMemoryError(ValueError):
    """Isi memori kosong."""

    def __init__(self) -> None:
        super().__init__("Isi memori kosong.")


class UnknownSensitivityError(ValueError):
    """Sensitivity di luar kontrak."""

    def __init__(self, value: str) -> None:
        super().__init__(f"sensitivity tidak dikenal: {value!r}")


class ForgetTargetError(ValueError):
    """Target forget tidak lengkap atau ambigu."""

    def __init__(self) -> None:
        super().__init__("target forget tidak valid")


class UnsupportedForgetError(ValueError):
    """Hard delete di luar tabel fakta tidak didukung."""

    def __init__(self) -> None:
        super().__init__("hard delete hanya didukung untuk knowledge_memory")


@dataclass(frozen=True)
class MemoryHit:
    """Satu item hasil recall atau remember."""

    source: str
    source_table: str
    source_id: int
    title: str
    text: str
    category: str
    score: float
    reasons: tuple[str, ...]
    sensitivity: str
    updated_at: str | None


@dataclass(frozen=True)
class RecallResult:
    """Hasil recall beserta metadata budget dan degradasi."""

    items: tuple[MemoryHit, ...]
    candidates: int
    token_estimate: int
    mode: str
    degraded: bool
    latency_ms: float


def _readonly(path: str) -> sqlite3.Connection:
    return connect_memory_db_readonly(path)


def _meta_for(
    conn: sqlite3.Connection, source_table: str, ids: Iterable[int]
) -> dict[int, dict[str, Any]]:
    if not table_exists(conn, "memory_meta"):
        return {}
    selected = sorted({int(item) for item in ids})
    if not selected:
        return {}
    placeholders = ",".join("?" for _ in selected)
    rows = conn.execute(
        f"SELECT source_id, sensitivity, importance, pinned, status, use_count "  # nosec B608
        f"FROM memory_meta WHERE source_table = ? AND source_id IN ({placeholders})",
        (source_table, *selected),
    ).fetchall()
    return {
        int(row["source_id"]): {
            "sensitivity": str(row["sensitivity"] or "normal"),
            "importance": float(row["importance"] or 0.5),
            "pinned": bool(row["pinned"]),
            "status": str(row["status"] or "active"),
            "use_count": int(row["use_count"] or 0),
        }
        for row in rows
    }


def _like_rows(
    path: str, user_id: int, query: str, limit: int
) -> list[dict[str, Any]]:
    conn = _readonly(path)
    try:
        if not table_exists(conn, "knowledge_memory"):
            return []
        pattern = f"%{query.strip().lower()}%"
        rows = conn.execute(
            "SELECT id, category, key_topic, content, updated_at "
            "FROM knowledge_memory WHERE user_id = ? "
            "AND (LOWER(key_topic) LIKE ? OR LOWER(content) LIKE ?) "
            "ORDER BY updated_at DESC LIMIT ?",
            (user_id, pattern, pattern, limit),
        ).fetchall()
        return [dict(row) | {"rank_score": None} for row in rows]
    finally:
        conn.close()


def _fact_rows(
    user_id: int, query: str, limit: int, db_path: str | None
) -> list[dict[str, Any]]:
    path = resolve_memory_db_path(db_path)
    default_path = resolve_memory_db_path()
    if db_path is None or os.path.abspath(path) == os.path.abspath(default_path):
        from alfa.core.db.wa_index import search_memories_ranked_sync

        return search_memories_ranked_sync(user_id, query, limit=limit)
    return _like_rows(path, user_id, query, limit)


def _pinned_rows(
    conn: sqlite3.Connection, user_id: int, limit: int
) -> list[dict[str, Any]]:
    """Fakta pinned aktif milik user; selalu masuk kandidat recall."""
    if not table_exists(conn, "memory_meta") or not table_exists(
        conn, "knowledge_memory"
    ):
        return []
    rows = conn.execute(
        "SELECT km.id, km.category, km.key_topic, km.content, km.updated_at "
        "FROM memory_meta m JOIN knowledge_memory km ON km.id = m.source_id "
        "WHERE m.source_table = 'knowledge_memory' AND m.user_id = ? "
        "AND km.user_id = ? AND m.pinned = 1 AND m.status = 'active' "
        "ORDER BY km.updated_at DESC LIMIT ?",
        (user_id, user_id, limit),
    ).fetchall()
    return [dict(row) | {"rank_score": None} for row in rows]


def _fact_candidates(
    user_id: int,
    query: str,
    *,
    limit: int,
    categories: set[str] | None,
    include_archived: bool,
    db_path: str | None,
) -> list[Candidate]:
    rows = _fact_rows(user_id, query, max(limit * 3, limit), db_path)

    conn = _readonly(resolve_memory_db_path(db_path))
    try:
        pinned = _pinned_rows(conn, user_id, limit)
        meta = _meta_for(
            conn,
            "knowledge_memory",
            (
                int(row["id"])
                for row in (*rows, *pinned)
            ),
        )
    finally:
        conn.close()

    merged: dict[int, dict[str, Any]] = {
        int(row["id"]): row for row in rows
    }
    for row in pinned:
        merged.setdefault(int(row["id"]), row)

    candidates: list[Candidate] = []
    for row in merged.values():
        source_id = int(row["id"])
        category = str(row.get("category") or "general")
        if categories is not None and category.lower() not in categories:
            continue
        extra = meta.get(source_id, {})
        status = str(extra.get("status", "active"))
        if status == "archived" and not include_archived:
            continue
        title = str(row.get("key_topic") or "")
        text = str(row.get("content") or "")
        rank_score = row.get("rank_score")
        raw_score = 0.0
        if rank_score is not None:
            try:
                raw_score = max(0.0, -float(rank_score))
            except (TypeError, ValueError):
                raw_score = 0.0
        candidates.append(
            Candidate(
                source="fact",
                source_table="knowledge_memory",
                source_id=source_id,
                title=title,
                text=text,
                category=category,
                updated_at=row.get("updated_at"),
                sensitivity=str(extra.get("sensitivity", "normal")),
                importance=float(
                    extra.get("importance", importance_for_category(category))
                ),
                use_count=int(extra.get("use_count", 0)),
                pinned=bool(extra.get("pinned", False)),
                status=status,
                raw_score=raw_score,
                lexical_coverage=lexical_coverage(query, f"{title} {text}"),
            )
        )
    return candidates


def _document_candidates(
    user_id: int,
    query: str,
    *,
    limit: int,
    categories: set[str] | None,
    include_archived: bool,
    db_path: str | None,
) -> tuple[list[Candidate], bool]:
    if not (query or "").strip():
        return [], False
    if local_first.mode() == "strict":
        # Backend embedding lokal belum di-wire sampai M4; jangan fallback cloud.
        return [], True

    from alfa.memory.vector import semantic_search

    try:
        rows = semantic_search(
            user_id=user_id,
            query=query,
            top_k=max(limit * 2, 8),
            db_path=db_path,
        )
    except _RETRIEVAL_ERR as exc:
        logger.debug("Recall dokumen dilewati: %s", exc)
        return [], True

    if not rows:
        return [], False

    doc_ids = [int(row["id"]) for row in rows if row.get("id") is not None]
    conn = _readonly(resolve_memory_db_path(db_path))
    try:
        meta = _meta_for(conn, "vector_knowledge_embeddings", doc_ids)
    finally:
        conn.close()

    candidates: list[Candidate] = []
    for row in rows:
        source_id = row.get("id")
        if source_id is None:
            continue
        category = str(row.get("category") or "general")
        if categories is not None and category.lower() not in categories:
            continue
        extra = meta.get(int(source_id), {})
        status = str(extra.get("status", "active"))
        if status == "archived" and not include_archived:
            continue
        title = str(row.get("doc_title") or "Dokumen")
        text = str(row.get("chunk_text") or "")
        raw_score = 0.0
        for key in ("hybrid_score", "similarity_score"):
            value = row.get(key)
            if value is not None:
                try:
                    raw_score = clamp01(float(value))
                    break
                except (TypeError, ValueError):
                    continue
        candidates.append(
            Candidate(
                source="document",
                source_table="vector_knowledge_embeddings",
                source_id=int(source_id),
                title=title,
                text=text,
                category=category,
                updated_at=row.get("created_at"),
                sensitivity=str(extra.get("sensitivity", "normal")),
                importance=float(
                    extra.get("importance", importance_for_category(category))
                ),
                use_count=int(extra.get("use_count", 0)),
                pinned=bool(extra.get("pinned", False)),
                status=status,
                raw_score=raw_score,
                lexical_coverage=lexical_coverage(query, f"{title} {text}"),
            )
        )
    return candidates, False


def _to_hit(scored: ScoredCandidate) -> MemoryHit:
    candidate = scored.candidate
    return MemoryHit(
        source=candidate.source,
        source_table=candidate.source_table,
        source_id=candidate.source_id,
        title=candidate.title,
        text=candidate.text[:_MAX_TEXT],
        category=candidate.category,
        score=scored.score,
        reasons=scored.reasons,
        sensitivity=candidate.sensitivity,
        updated_at=candidate.updated_at,
    )


def _touch_usage(
    user_id: int, rows: Iterable[ScoredCandidate], db_path: str | None
) -> None:
    facts = [
        (row.candidate.source_id, user_id)
        for row in rows
        if row.candidate.source == "fact"
    ]
    if not facts:
        return
    path = resolve_memory_db_path(db_path)
    try:
        conn = connect_memory_db(path)
        try:
            if not table_exists(conn, "memory_meta"):
                return
            conn.executemany(
                "UPDATE memory_meta SET use_count = use_count + 1, "
                "last_used_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP "
                "WHERE source_table = 'knowledge_memory' AND source_id = ? "
                "AND user_id = ?",
                facts,
            )
            conn.commit()
        finally:
            conn.close()
    except _RETRIEVAL_ERR as exc:
        logger.debug("Update usage Memory v2 dilewati: %s", exc)


def recall(
    user_id: int,
    query: str,
    limit: int | None = None,
    token_budget: int | None = None,
    categories: list[str] | None = None,
    include_archived: bool = False,
    db_path: str | None = None,
    *,
    now: datetime | None = None,
) -> RecallResult:
    """Recall hybrid fakta + dokumen dengan ranking, dedup, dan budget."""
    started = time.perf_counter()
    mode = config.memory_mode()
    item_limit = max(1, int(limit if limit is not None else config.recall_items()))
    budget = max(
        128, int(token_budget if token_budget is not None else config.recall_tokens())
    )
    category_filter = (
        {item.strip().lower() for item in categories if item.strip()}
        if categories
        else None
    )
    degraded = False
    candidates: list[Candidate] = []

    try:
        candidates.extend(
            _fact_candidates(
                user_id,
                query,
                limit=item_limit,
                categories=category_filter,
                include_archived=include_archived,
                db_path=db_path,
            )
        )
    except _RETRIEVAL_ERR as exc:
        logger.debug("Recall fakta dilewati: %s", exc)
        degraded = True

    docs, docs_degraded = _document_candidates(
        user_id,
        query,
        limit=item_limit,
        categories=category_filter,
        include_archived=include_archived,
        db_path=db_path,
    )
    candidates.extend(docs)
    degraded = degraded or docs_degraded

    ranked = rank(
        candidates,
        limit=item_limit,
        token_budget=budget,
        now=now,
        halflife_days=config.recall_halflife_days(),
    )
    if mode == "on":
        _touch_usage(user_id, ranked, db_path)

    return RecallResult(
        items=tuple(_to_hit(row) for row in ranked),
        candidates=len(candidates),
        token_estimate=token_estimate(ranked),
        mode=mode,
        degraded=degraded,
        latency_ms=round((time.perf_counter() - started) * 1000, 2),
    )


def remember(
    user_id: int,
    key_topic: str,
    content: str,
    category: str = "general",
    source: str = "manual",
    sensitivity: str = "normal",
    importance: float | None = None,
    db_path: str | None = None,
) -> MemoryHit:
    """Simpan fakta + sidecar, dengan revisi hanya bila isi berubah."""
    key = key_topic.strip().lower()
    body = content.strip()
    if not key or not body:
        raise EmptyMemoryError()
    normalized_sensitivity = (sensitivity or "normal").strip().lower()
    if normalized_sensitivity not in _SENSITIVITIES:
        raise UnknownSensitivityError(normalized_sensitivity)

    normalized_category = (category or "general").strip().lower() or "general"
    path = resolve_memory_db_path(db_path)
    ensure_memory_schema(path)

    conn = connect_memory_db(path)
    try:
        old = conn.execute(
            "SELECT id, category, content, updated_at FROM knowledge_memory "
            "WHERE user_id = ? AND LOWER(key_topic) = ?",
            (user_id, key),
        ).fetchone()
        conn.execute(
            "INSERT INTO knowledge_memory "
            "(user_id, category, key_topic, content, updated_at) "
            "VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP) "
            "ON CONFLICT(user_id, key_topic) DO UPDATE SET "
            "content = excluded.content, category = excluded.category, "
            "updated_at = CURRENT_TIMESTAMP",
            (user_id, normalized_category, key, body),
        )
        new = conn.execute(
            "SELECT id, category, content, updated_at FROM knowledge_memory "
            "WHERE user_id = ? AND LOWER(key_topic) = ?",
            (user_id, key),
        ).fetchone()
        if new is None:
            raise EmptyMemoryError()

        source_id = int(new["id"])
        if old is not None and text_hash(str(old["content"])) != text_hash(body):
            conn.execute(
                "INSERT INTO memory_revisions "
                "(user_id, source_table, source_id, key_topic, category, "
                "content, content_hash, reason) "
                "VALUES (?, 'knowledge_memory', ?, ?, ?, ?, ?, 'update')",
                (
                    user_id,
                    int(old["id"]),
                    key,
                    str(old["category"] or "general"),
                    str(old["content"]),
                    text_hash(str(old["content"])),
                ),
            )

        resolved_importance = clamp01(
            importance
            if importance is not None
            else importance_for_category(normalized_category)
        )
        metadata = json.dumps({"source": source}, ensure_ascii=False)
        conn.execute(
            "INSERT INTO memory_meta "
            "(source_table, source_id, user_id, sensitivity, importance, "
            "metadata_json) VALUES ('knowledge_memory', ?, ?, ?, ?, ?) "
            "ON CONFLICT(source_table, source_id) DO UPDATE SET "
            "user_id = excluded.user_id, sensitivity = excluded.sensitivity, "
            "importance = excluded.importance, status = 'active', "
            "metadata_json = CASE WHEN memory_meta.metadata_json = '{}' "
            "THEN excluded.metadata_json ELSE memory_meta.metadata_json END, "
            "updated_at = CURRENT_TIMESTAMP",
            (
                source_id,
                user_id,
                normalized_sensitivity,
                resolved_importance,
                metadata,
            ),
        )
        conn.commit()
        return MemoryHit(
            source="fact",
            source_table="knowledge_memory",
            source_id=source_id,
            title=key,
            text=body[:_MAX_TEXT],
            category=str(new["category"] or normalized_category),
            score=1.0,
            reasons=("remember", source),
            sensitivity=normalized_sensitivity,
            updated_at=str(new["updated_at"]) if new["updated_at"] else None,
        )
    finally:
        conn.close()


def _source_exists(
    conn: sqlite3.Connection, source_table: str, source_id: int, user_id: int
) -> bool:
    row = conn.execute(
        f"SELECT 1 FROM {source_table} WHERE id = ? AND user_id = ?",  # nosec B608
        (source_id, user_id),
    ).fetchone()
    return row is not None


def forget(
    user_id: int,
    key_topic: str | None = None,
    source_table: str | None = None,
    source_id: int | None = None,
    hard: bool = False,
    db_path: str | None = None,
) -> int:
    """Arsipkan (default) atau hapus permanen satu fakta/entri sidecar."""
    has_topic = bool((key_topic or "").strip())
    has_source = source_table is not None or source_id is not None
    if has_topic == has_source:
        raise ForgetTargetError()
    if has_source and (source_table is None or source_id is None):
        raise ForgetTargetError()
    if source_table is not None and source_table not in SOURCE_TABLES:
        raise ForgetTargetError()
    if hard and source_table is not None and source_table != "knowledge_memory":
        raise UnsupportedForgetError()

    path = resolve_memory_db_path(db_path)
    ensure_memory_schema(path)
    conn = connect_memory_db(path)
    try:
        target_table = source_table
        target_id = source_id
        if has_topic:
            row = conn.execute(
                "SELECT id FROM knowledge_memory "
                "WHERE user_id = ? AND LOWER(key_topic) = ?",
                (user_id, str(key_topic).strip().lower()),
            ).fetchone()
            if row is None:
                return 0
            target_table = "knowledge_memory"
            target_id = int(row["id"])

        if target_table is None or target_id is None:
            raise ForgetTargetError()
        if not table_exists(conn, target_table):
            return 0
        exists = _source_exists(conn, target_table, target_id, user_id)
        if not exists:
            return 0

        if hard:
            conn.execute(
                "DELETE FROM memory_revisions WHERE source_table = ? "
                "AND source_id = ? AND user_id = ?",
                (target_table, target_id, user_id),
            )
            conn.execute(
                "DELETE FROM memory_meta WHERE source_table = ? "
                "AND source_id = ? AND user_id = ?",
                (target_table, target_id, user_id),
            )
            conn.execute(
                "DELETE FROM knowledge_memory WHERE id = ? AND user_id = ?",
                (target_id, user_id),
            )
        else:
            conn.execute(
                "INSERT INTO memory_meta "
                "(source_table, source_id, user_id, status) VALUES (?, ?, ?, 'archived') "
                "ON CONFLICT(source_table, source_id) DO UPDATE SET "
                "status = 'archived', updated_at = CURRENT_TIMESTAMP",
                (target_table, target_id, user_id),
            )
        conn.commit()
        return 1
    finally:
        conn.close()


def health(
    user_id: int | None = None,
    *,
    db_path: str | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Ringkasan jumlah per status/tabel; tidak pernah mengembalikan isi."""
    from alfa.memory.schema import memory_status

    status = memory_status(db_path, env=env)
    path = str(status["db_path"])
    statuses: dict[str, int] = {}
    if status["schema"] and os.path.exists(path):
        conn = _readonly(path)
        try:
            if user_id is None:
                rows = conn.execute(
                    "SELECT status, COUNT(*) FROM memory_meta GROUP BY status"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT status, COUNT(*) FROM memory_meta "
                    "WHERE user_id = ? GROUP BY status",
                    (user_id,),
                ).fetchall()
            statuses = {str(row[0]): int(row[1]) for row in rows}
        finally:
            conn.close()

    return {
        "mode": status["memory_v2"],
        "schema": status["schema"],
        "sources": status["source_tables"],
        "meta_rows": status["meta_rows"],
        "revisions": status["revision_rows"],
        "statuses": statuses,
        "orphans": status["orphans"],
        "db_size_bytes": os.path.getsize(path) if os.path.exists(path) else 0,
    }


def shadow_sampled(
    env: Mapping[str, str] | None = None,
    rng: random.Random | None = None,
) -> bool:
    """True bila giliran ini masuk sampel shadow."""
    return (rng or random).random() < config.shadow_sample(env)


def _identity(title: str, text: str) -> tuple[str, str]:
    return (title.strip().lower(), text_hash(text[:700]))


def shadow_compare(
    user_id: int,
    query: str,
    legacy_items: Iterable[Mapping[str, Any]],
    *,
    db_path: str | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Bandingkan recall v2 dengan hasil legacy di latar; tidak pernah raise.

    Log tidak memuat isi memori atau query, hanya jumlah, overlap, latensi,
    dan status degradasi.
    """
    if config.memory_mode(env) != "shadow":
        return {"skipped": True, "reason": "mode"}

    started = time.perf_counter()
    legacy = list(legacy_items)
    legacy_keys = [
        _identity(
            str(item.get("key_topic") or item.get("title") or ""),
            str(item.get("content") or item.get("text") or ""),
        )
        for item in legacy[:5]
    ]
    try:
        result = recall(user_id, query, db_path=db_path)
    except _SHADOW_ERR as exc:
        logger.warning("memory_v2_shadow gagal: %s", exc)
        return {"skipped": False, "error": type(exc).__name__}

    v2_keys = [_identity(item.title, item.text) for item in result.items[:5]]
    denominator = max(1, min(5, max(len(legacy_keys), len(v2_keys))))
    overlap = len(set(legacy_keys) & set(v2_keys)) / denominator
    latency_ms = (time.perf_counter() - started) * 1000
    logger.info(
        "memory_v2_shadow legacy=%d v2=%d overlap5=%.2f latency_ms=%.0f degraded=%d",
        len(legacy),
        len(result.items),
        overlap,
        latency_ms,
        int(result.degraded),
    )
    return {
        "skipped": False,
        "legacy": len(legacy),
        "v2": len(result.items),
        "overlap5": round(overlap, 4),
        "latency_ms": round(latency_ms, 2),
        "degraded": result.degraded,
    }
