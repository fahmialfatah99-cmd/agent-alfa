"""Tes ranker Memory v2 (skor, dedup, MMR, budget) tanpa DB."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from alfa.memory.ranker import (
    Candidate,
    apply_budget,
    deduplicate,
    lexical_coverage,
    rank,
    recency_score,
    score_candidates,
    token_estimate,
    tokenize,
)


def _candidate(
    source_id: int,
    text: str,
    *,
    raw_score: float = 1.0,
    coverage: float = 1.0,
    pinned: bool = False,
    status: str = "active",
    updated_at: str | None = None,
    source: str = "fact",
    table: str = "knowledge_memory",
) -> Candidate:
    return Candidate(
        source=source,
        source_table=table,
        source_id=source_id,
        title=f"judul-{source_id}",
        text=text,
        category="general",
        updated_at=updated_at,
        pinned=pinned,
        status=status,
        raw_score=raw_score,
        lexical_coverage=coverage,
    )


def test_tokenize_drops_stopwords_and_short_tokens():
    assert tokenize("Saya suka kopi di Jakarta") == {"suka", "kopi", "jakarta"}


def test_lexical_coverage_measures_query_terms():
    assert lexical_coverage("kopi jakarta", "kopi enak dari jakarta") == 1.0
    assert lexical_coverage("kopi jakarta", "kopi enak") == 0.5
    assert lexical_coverage("", "kopi") == 0.0


def test_recency_halflife_and_unknown():
    now = datetime(2026, 12, 3, 12, 0, 0)
    assert recency_score("2026-12-03 12:00:00", now=now) == pytest.approx(1.0)
    assert recency_score("2026-11-03 12:00:00", now=now) == pytest.approx(0.5)
    assert recency_score("2026-10-04 12:00:00", now=now) == pytest.approx(0.25)
    assert recency_score(None, now=now) == 0.5
    assert recency_score("2099-01-01 00:00:00", now=now) == 1.0


def test_higher_relevance_ranks_first():
    now = datetime(2026, 12, 3, 12, 0, 0)
    scored = score_candidates(
        [
            _candidate(1, "alpha", raw_score=10.0, coverage=1.0),
            _candidate(2, "beta", raw_score=1.0, coverage=0.2),
        ],
        now=now,
    )

    assert scored[0].candidate.source_id == 1
    assert scored[0].score > scored[1].score


def test_pinned_gets_bonus_and_reason():
    now = datetime(2026, 12, 3, 12, 0, 0)
    plain = score_candidates([_candidate(1, "alpha")], now=now)[0]
    pinned = score_candidates([_candidate(2, "alpha", pinned=True)], now=now)[0]

    assert pinned.score > plain.score
    assert "pinned" in pinned.reasons


def test_superseded_is_penalized():
    now = datetime(2026, 12, 3, 12, 0, 0)
    active = score_candidates([_candidate(1, "alpha")], now=now)[0]
    old = score_candidates(
        [_candidate(2, "alpha", status="superseded")], now=now
    )[0]

    assert old.score < active.score
    assert "superseded" in old.reasons


def test_recent_items_rank_above_old_ones():
    now = datetime(2026, 12, 3, 12, 0, 0)
    recent = (now - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
    old = (now - timedelta(days=365)).strftime("%Y-%m-%d %H:%M:%S")
    scored = score_candidates(
        [
            _candidate(1, "alpha", updated_at=recent),
            _candidate(2, "beta", updated_at=old),
        ],
        now=now,
    )

    assert scored[0].candidate.source_id == 1


def test_deduplicate_removes_identical_and_near_duplicates():
    now = datetime(2026, 12, 3, 12, 0, 0)
    scored = score_candidates(
        [
            _candidate(1, "satu dua tiga empat lima enam tujuh delapan"),
            _candidate(2, "satu dua tiga empat lima enam tujuh delapan"),
            _candidate(
                3, "satu dua tiga empat lima enam tujuh delapan sembilan"
            ),
            _candidate(4, "mobil merah melaju cepat di jalan"),
        ],
        now=now,
    )

    kept = deduplicate(scored)

    assert [row.candidate.source_id for row in kept] == [1, 4]


def test_mmr_prefers_diverse_item():
    now = datetime(2026, 12, 3, 12, 0, 0)
    candidates = [
        _candidate(1, "apel jeruk mangga pisang anggur", raw_score=1.0),
        _candidate(2, "apel jeruk mangga pisang", raw_score=0.9),
        _candidate(3, "mobil merah", raw_score=0.8),
    ]
    selected = rank(candidates, limit=2, token_budget=1000, now=now)

    assert {row.candidate.source_id for row in selected} == {1, 3}


def test_budget_caps_items_tokens_and_prioritizes_pinned():
    now = datetime(2026, 12, 3, 12, 0, 0)
    candidates = [
        _candidate(index, "x" * 100, raw_score=float(10 - index))
        for index in range(1, 11)
    ]
    candidates.append(
        _candidate(99, "y" * 100, raw_score=0.1, pinned=True)
    )

    selected = apply_budget(
        score_candidates(candidates, now=now), limit=8, token_budget=100
    )

    assert len(selected) <= 8
    assert token_estimate(selected) <= 150
    assert selected[0].candidate.source_id == 99


def test_deterministic_tie_break_by_source_then_id():
    now = datetime(2026, 12, 3, 12, 0, 0)
    scored = score_candidates(
        [
            _candidate(2, "teks sama", table="knowledge_memory"),
            _candidate(1, "teks sama", table="knowledge_memory"),
        ],
        now=now,
    )

    assert [row.candidate.source_id for row in scored] == [1, 2]
