"""Tes fixture dan benchmark MRR@5 Memory v2 (sintetis, tanpa data produksi)."""

from __future__ import annotations

import json
from pathlib import Path

from scripts import bench_memory_v2 as bench


def _fixture_path() -> Path:
    return Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "memory_v2" / "mrr_queries.json"


def test_fixture_has_40_labeled_queries():
    fixture = bench.load_fixture(_fixture_path())

    assert len(fixture["queries"]) == 40
    assert len({item["query"] for item in fixture["queries"]}) == 40
    assert all(item["relevant"] for item in fixture["queries"])


def test_mrr_meets_target_and_beats_legacy(tmp_path):
    fixture = bench.load_fixture(_fixture_path())
    path = tmp_path / "bench.db"

    counts = bench.seed_database(path, fixture)
    report = bench.evaluate(path, fixture)

    assert counts["facts"] == 120
    assert counts["chunks"] == 0
    assert counts["vss"] is False
    assert report["queries"] == 40
    assert report["v2_mrr_at_5"] >= 0.75
    assert report["v2_mrr_at_5"] >= report["legacy_mrr_at_5"]
    assert report["losses"] == 0
    if report["legacy_mrr_at_5"] > 0:
        assert report["delta_pct"] >= 10.0
    assert report["p95_latency_ms"] < 1000


def test_seed_supports_facts_and_chunks(tmp_path):
    fixture = bench.load_fixture(_fixture_path())
    path = tmp_path / "bench.db"

    counts = bench.seed_database(path, fixture, facts=150, chunks=5)

    assert counts["facts"] == 150
    assert counts["chunks"] == 5
    assert isinstance(counts["vss"], bool)


def test_benchmark_cli_json(tmp_path, capsys):
    output = tmp_path / "report.json"

    code = bench.main(["--json", "--output", str(output)])
    payload = json.loads(capsys.readouterr().out)

    assert code == 0
    assert payload["queries"] == 40
    assert payload["v2_mrr_at_5"] >= 0.75
    assert json.loads(output.read_text(encoding="utf-8"))["queries"] == 40
