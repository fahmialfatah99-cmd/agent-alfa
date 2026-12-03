"""Ranker Memory v2: skor, deduplikasi, MMR, dan budget.

Modul ini murni (tanpa DB/jaringan) supaya deterministik dan mudah diuji.
Skor mengikuti RFC-003 §6.7:

    relevance  = 0.65 * hybrid + 0.35 * lexical_coverage
    recency    = 0.5 ** (age_days / halflife)
    usage      = min(1, log1p(use_count) / log1p(20))
    score      = 0.55*relevance + 0.15*recency + 0.15*importance
               + 0.10*usage + 0.05*pinned
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime

_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")
_STOPWORDS = frozenset(
    {
        "ada",
        "adalah",
        "akan",
        "atau",
        "bagi",
        "dalam",
        "dan",
        "dari",
        "dengan",
        "di",
        "ini",
        "itu",
        "jika",
        "juga",
        "ke",
        "kita",
        "mereka",
        "pada",
        "saya",
        "sebagai",
        "sudah",
        "tidak",
        "untuk",
        "yang",
        "the",
        "and",
        "for",
        "from",
        "with",
    }
)
_MAX_TEXT = 700
_HARD_CAP_FACTOR = 1.5


@dataclass(frozen=True)
class Candidate:
    """Satu kandidat memori sebelum/sesudah diskor."""

    source: str
    source_table: str
    source_id: int
    title: str
    text: str
    category: str = "general"
    updated_at: str | None = None
    sensitivity: str = "normal"
    importance: float = 0.5
    use_count: int = 0
    pinned: bool = False
    status: str = "active"
    raw_score: float = 0.0
    lexical_coverage: float = 0.0


@dataclass(frozen=True)
class ScoredCandidate:
    """Kandidat dengan skor akhir dan alasan ranking."""

    candidate: Candidate
    score: float
    reasons: tuple[str, ...] = ()


def tokenize(text: str) -> set[str]:
    """Token kata sederhana untuk coverage/Jaccard."""
    return {
        token
        for token in _TOKEN_RE.findall((text or "").lower())
        if token not in _STOPWORDS
    }


def jaccard(left: set[str], right: set[str]) -> float:
    """Jaccard similarity dua himpunan token."""
    if not left or not right:
        return 0.0
    union = left | right
    if not union:
        return 0.0
    return len(left & right) / len(union)


def lexical_coverage(query: str, text: str) -> float:
    """Fraksi token query yang muncul di teks (0..1)."""
    query_tokens = tokenize(query)
    if not query_tokens:
        return 0.0
    return len(query_tokens & tokenize(text)) / len(query_tokens)


def clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def text_hash(text: str) -> str:
    return hashlib.sha256((text or "").strip().encode("utf-8")).hexdigest()


def importance_for_category(category: str) -> float:
    """Default importance bila sidecar belum punya nilai eksplisit."""
    normalized = (category or "").strip().lower()
    if normalized in {"preference", "preferensi", "favorite", "favorit"}:
        return 0.7
    if normalized in {"project", "proyek"}:
        return 0.6
    return 0.5


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    raw = str(value).strip()
    for fmt, size in (
        ("%Y-%m-%d %H:%M:%S", 19),
        ("%Y-%m-%dT%H:%M:%S", 19),
        ("%Y-%m-%d", 10),
    ):
        try:
            return datetime.strptime(raw[:size], fmt)
        except ValueError:
            continue
    return None


def recency_score(
    updated_at: str | None,
    *,
    now: datetime | None = None,
    halflife_days: float = 30.0,
) -> float:
    """Skor recency 0..1; timestamp tidak dikenal diberi nilai netral 0.5."""
    parsed = _parse_datetime(updated_at)
    if parsed is None:
        return 0.5
    today = now or datetime.now()
    age_days = max(0.0, (today - parsed).total_seconds() / 86400.0)
    halflife = max(1.0, float(halflife_days))
    return clamp01(0.5 ** (age_days / halflife))


def usage_score(use_count: int) -> float:
    return clamp01(math.log1p(max(0, int(use_count))) / math.log1p(20))


def _minmax(values: list[float]) -> list[float]:
    if not values:
        return []
    low = min(values)
    high = max(values)
    if high - low < 1e-12:
        return [1.0 if value > 0 else 0.0 for value in values]
    return [(value - low) / (high - low) for value in values]


def _normalize_by_source(candidates: Iterable[Candidate]) -> list[Candidate]:
    items = list(candidates)
    facts = [item for item in items if item.source == "fact"]
    docs = [item for item in items if item.source != "fact"]
    if facts:
        normalized = _minmax([max(0.0, item.raw_score) for item in facts])
        facts = [
            replace(item, raw_score=score)
            for item, score in zip(facts, normalized, strict=True)
        ]
    docs = [replace(item, raw_score=clamp01(item.raw_score)) for item in docs]
    return facts + docs


def score_candidates(
    candidates: Iterable[Candidate],
    *,
    now: datetime | None = None,
    halflife_days: float = 30.0,
) -> list[ScoredCandidate]:
    """Hitung skor akhir dan urutkan deterministik."""
    normalized = _normalize_by_source(candidates)
    scored: list[ScoredCandidate] = []
    for item in normalized:
        relevance = 0.65 * clamp01(item.raw_score) + 0.35 * clamp01(
            item.lexical_coverage
        )
        recency = recency_score(item.updated_at, now=now, halflife_days=halflife_days)
        usage = usage_score(item.use_count)
        pinned = 1.0 if item.pinned else 0.0
        score = (
            0.55 * relevance
            + 0.15 * recency
            + 0.15 * clamp01(item.importance)
            + 0.10 * usage
            + 0.05 * pinned
        )
        reasons: list[str] = []
        if item.pinned:
            reasons.append("pinned")
        if item.status == "superseded":
            score *= 0.25
            reasons.append("superseded")
        if item.source == "fact":
            reasons.append("bm25" if item.raw_score > 0 else "lexical")
        else:
            reasons.append("semantic")
        scored.append(
            ScoredCandidate(
                candidate=item,
                score=round(clamp01(score), 6),
                reasons=tuple(reasons),
            )
        )

    return sorted(
        scored,
        key=lambda row: (
            -row.score,
            row.candidate.source_table,
            row.candidate.source_id,
        ),
    )


def deduplicate(
    scored: Iterable[ScoredCandidate], *, threshold: float = 0.85
) -> list[ScoredCandidate]:
    """Buang duplikat teks identik atau Jaccard > threshold."""
    kept: list[ScoredCandidate] = []
    seen_hashes: set[str] = set()
    seen_tokens: list[set[str]] = []
    for row in scored:
        digest = text_hash(row.candidate.text)
        tokens = tokenize(row.candidate.text)
        if digest in seen_hashes:
            continue
        if any(jaccard(tokens, other) > threshold for other in seen_tokens):
            continue
        seen_hashes.add(digest)
        seen_tokens.append(tokens)
        kept.append(row)
    return kept


def _mmr_select(
    scored: list[ScoredCandidate],
    limit: int,
    *,
    lambda_value: float = 0.7,
) -> list[ScoredCandidate]:
    """Greedy MMR; pinned selalu masuk lebih dulu."""
    pinned = [row for row in scored if row.candidate.pinned]
    rest = [row for row in scored if not row.candidate.pinned]
    selected: list[ScoredCandidate] = pinned[:limit]
    pool = list(rest)

    while pool and len(selected) < limit:
        selected_tokens = [tokenize(row.candidate.text) for row in selected]
        best_index = 0
        best_value = -1.0
        for index, row in enumerate(pool):
            tokens = tokenize(row.candidate.text)
            redundancy = max(
                (jaccard(tokens, other) for other in selected_tokens), default=0.0
            )
            value = lambda_value * row.score - (1.0 - lambda_value) * redundancy
            if value > best_value + 1e-12:
                best_value = value
                best_index = index
        selected.append(pool.pop(best_index))

    return selected


def apply_budget(
    scored: Iterable[ScoredCandidate],
    *,
    limit: int,
    token_budget: int,
) -> list[ScoredCandidate]:
    """Batasi item dan token; pinned diprioritaskan, hard cap 1.5x budget."""
    rows = list(scored)
    if limit <= 0 or token_budget <= 0:
        return []

    hard_cap = math.ceil(token_budget * _HARD_CAP_FACTOR)
    ordered = sorted(
        rows,
        key=lambda row: (
            -int(row.candidate.pinned),
            -row.score,
            row.candidate.source_table,
            row.candidate.source_id,
        ),
    )
    selected: list[ScoredCandidate] = []
    used = 0
    for row in ordered:
        if len(selected) >= limit:
            break
        cost = math.ceil(len(row.candidate.text[:_MAX_TEXT]) / 4)
        if used + cost > hard_cap:
            continue
        selected.append(row)
        used += cost

    return sorted(
        selected,
        key=lambda row: (
            -int(row.candidate.pinned),
            -row.score,
            row.candidate.source_table,
            row.candidate.source_id,
        ),
    )


def rank(
    candidates: Iterable[Candidate],
    *,
    limit: int = 8,
    token_budget: int = 1200,
    now: datetime | None = None,
    halflife_days: float = 30.0,
    diversify: bool = True,
    mmr_lambda: float = 0.7,
) -> list[ScoredCandidate]:
    """Pipeline lengkap: skor → dedup → MMR → budget."""
    scored = score_candidates(
        candidates, now=now, halflife_days=halflife_days
    )
    deduped = deduplicate(scored)
    if diversify:
        selected = _mmr_select(deduped, max(0, limit), lambda_value=mmr_lambda)
    else:
        selected = deduped[: max(0, limit)]
    return apply_budget(selected, limit=limit, token_budget=token_budget)


def token_estimate(rows: Iterable[ScoredCandidate]) -> int:
    return sum(math.ceil(len(row.candidate.text[:_MAX_TEXT]) / 4) for row in rows)
