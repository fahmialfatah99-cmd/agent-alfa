"""Tes context builder untuk item Memory v2 (M3)."""

from __future__ import annotations

from types import SimpleNamespace

from alfa.bot.pipeline import context_builder as cb


def _hit(source: str, title: str, text: str, category: str = "general"):
    return SimpleNamespace(
        source=source,
        title=title,
        text=text,
        category=category,
        sensitivity="normal",
    )


def _no_graph(**_kwargs):
    return ""


def test_recall_result_replaces_legacy_and_skips_autorag(monkeypatch):
    def _fail(*_args, **_kwargs):
        raise AssertionError

    monkeypatch.setattr("alfa.memory.vector.semantic_search", _fail)
    monkeypatch.setattr(
        "alfa.memory.graph_rag.get_pre_turn_graph_context", _no_graph
    )
    result = SimpleNamespace(
        items=(
            _hit("fact", "warna", "biru", category="preference"),
            _hit("document", "manual.pdf", "isi dokumen proyek"),
        )
    )

    block = cb.build_memory_block(
        7,
        "jelaskan dokumen proyek yang penting",
        ["legacy"],
        [],
        "",
        recall_result=result,
    )

    assert "[preference] warna: biru" in block
    assert "[manual.pdf] isi dokumen proyek" in block
    assert "legacy" not in block


def test_empty_recall_result_keeps_graph_and_compaction(monkeypatch):
    monkeypatch.setattr(
        "alfa.memory.graph_rag.get_pre_turn_graph_context", _no_graph
    )
    result = SimpleNamespace(items=())
    triples = [{"entity": "A", "relation": "R", "target_value": "B"}]

    block = cb.build_memory_block(
        7,
        "halo",
        ["legacy"],
        triples,
        "RINGKASAN",
        recall_result=result,
    )

    assert "legacy" not in block
    assert "A -> [R] -> B" in block
    assert "RINGKASAN" in block


def test_default_none_keeps_legacy_facts_and_autorag(monkeypatch):
    hits = [
        {
            "doc_title": "lama.pdf",
            "chunk_text": "isi dokumen lama",
            "similarity_score": 0.9,
        }
    ]
    monkeypatch.setattr(
        "alfa.memory.vector.semantic_search", lambda **_kwargs: hits
    )
    monkeypatch.setattr(
        "alfa.memory.graph_rag.get_pre_turn_graph_context", _no_graph
    )
    memories = [
        {"category": "general", "key_topic": "fakta", "content": "fakta lama"}
    ]

    block = cb.build_memory_block(
        7, "jelaskan dokumen proyek yang penting", memories, [], ""
    )

    assert "fakta lama" in block
    assert "lama.pdf" in block


def test_recall_result_without_items_does_not_emit_fact_header(monkeypatch):
    monkeypatch.setattr(
        "alfa.memory.graph_rag.get_pre_turn_graph_context", _no_graph
    )

    block = cb.build_memory_block(
        7,
        "halo",
        ["legacy"],
        [],
        "",
        recall_result=SimpleNamespace(items=()),
    )

    assert "FAKTA & CATATAN PRIBADI TERSIMPAN" not in block
    assert "legacy" not in block
