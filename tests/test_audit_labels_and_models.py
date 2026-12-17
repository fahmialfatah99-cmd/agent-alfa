"""Tes audit tahap label jujur + model mati (tanpa panggilan jaringan/data produksi)."""

from __future__ import annotations

import asyncio
import sqlite3
from types import SimpleNamespace
from typing import Any

import pytest

from alfa.core import model_defaults as md
from alfa.core.brain import circuit_breaker
from alfa.core.brain.model_router import route_candidate_models


@pytest.fixture(autouse=True)
def _clean_circuit_breaker():
    circuit_breaker.reset_circuit_breaker()
    yield
    circuit_breaker.reset_circuit_breaker()


# ---------------------------------------------------------------------------
# Single source of truth: default/fallback live, DEAD_MODELS konsisten
# ---------------------------------------------------------------------------


def test_model_defaults_are_live_and_dead_helpers_work():
    assert md.DEFAULT_GEMINI_MODEL == "gemini-3.8-flash"
    assert not md.is_dead_model(md.DEFAULT_GEMINI_MODEL)
    assert not md.is_dead_model_or_variant(md.DEFAULT_GEMINI_MODEL)

    for model in (
        *md.DEFAULT_LIGHT_MODELS,
        *md.DEFAULT_HEAVY_MODELS,
        *md.FALLBACK_GEMINI_MODELS,
    ):
        assert not md.is_dead_model(model), model

    for dead in ("m1", "gemini-3.6-flash", "gemini-3.7-flash", "gemini-2.5-flash"):
        assert md.is_dead_model(dead)
        assert md.is_dead_model_or_variant(dead)
        assert md.is_dead_model_or_variant(f"ag/{dead}")

    assert not md.is_dead_model("gemini-3.5-flash")
    assert not md.is_dead_model("gemini-3.5-flash-lite")
    assert not md.is_dead_model_or_variant("nvidia/deepseek-ai/deepseek-v4-pro")

    assert md.resolve_live_model("gemini-3.8-flash") == "gemini-3.8-flash"
    assert md.resolve_live_model("gemini-3.6-flash") == md.DEFAULT_GEMINI_MODEL
    assert md.resolve_live_model("m1", fallback="gemini-3.7-flash") == md.DEFAULT_GEMINI_MODEL
    assert md.resolve_live_model("", fallback="gemini-3.8-flash-lite") == "gemini-3.8-flash-lite"
    assert md.resolve_live_model(None) == md.DEFAULT_GEMINI_MODEL


# ---------------------------------------------------------------------------
# Model router: buang model mati dari override/base/fallback dan beri fallback live
# ---------------------------------------------------------------------------


def test_model_router_filters_dead_models_everywhere():
    candidates = route_candidate_models(
        user_prompt="halo apa kabar",
        base_model="gemini-3.7-flash",
        fallback_chain=["m1", "gemini-3.6-flash", "gemini-3.5-flash"],
    )
    assert candidates
    assert all(not md.is_dead_model(m) for m in candidates)
    assert "gemini-3.5-flash" in candidates

    override_candidates = route_candidate_models(
        user_prompt="tulis kode python",
        base_model="gemini-3.8-flash",
        fallback_chain=["gemini-3.6-flash"],
        override_model="gemini-2.5-flash",
    )
    assert override_candidates
    assert all(not md.is_dead_model(m) for m in override_candidates)
    assert md.DEFAULT_GEMINI_MODEL in override_candidates

    only_dead = route_candidate_models(
        user_prompt="halo",
        base_model="m1",
        fallback_chain=["gemini-3.6-flash", "gemini-3.7-flash"],
        override_model="gemini-2.5-flash",
    )
    assert only_dead == [md.DEFAULT_GEMINI_MODEL]


# ---------------------------------------------------------------------------
# Katalog dashboard & CLI bebas model mati
# ---------------------------------------------------------------------------


def test_static_provider_catalogs_have_no_dead_models():
    from alfa.dashboard.routes.system.provider_catalog import PROVIDER_MODELS

    for provider, entries in PROVIDER_MODELS.items():
        for entry in entries:
            mid = entry.get("id") if isinstance(entry, dict) else str(entry)
            assert not md.is_dead_model_or_variant(mid), (provider, mid)

    from alfa.core.cli import providers_catalog as pc

    for provider, info in pc.PROVIDERS_CATALOG.items():
        if not isinstance(info, dict):
            continue
        for mid in info.get("models", []):
            assert not md.is_dead_model_or_variant(mid), (provider, mid)
        assert not md.is_dead_model_or_variant(info.get("default_model")), provider

    assert pc.PROVIDERS_CATALOG["google"]["default_model"] == md.DEFAULT_GEMINI_MODEL


def test_sync_providers_catalog_filters_dead_live_models(monkeypatch):
    from alfa.core.cli import providers_catalog as pc

    class _Resp:
        status_code = 200

        @staticmethod
        def json():
            return {
                "data": [
                    {"id": "ag/gemini-3.6-flash"},
                    {"id": "ag/gemini-3.7-flash"},
                    {"id": "ag/test-live-from-router"},
                ]
            }

    monkeypatch.setattr(pc.requests, "get", lambda *a, **k: _Resp())
    copied = {
        k: {**v, "models": list(v.get("models", []))}
        for k, v in pc.PROVIDERS_CATALOG.items()
        if isinstance(v, dict)
    }
    monkeypatch.setattr(pc, "PROVIDERS_CATALOG", copied)

    pc.sync_providers_catalog()

    assert "ag/test-live-from-router" in pc.PROVIDERS_CATALOG["9router"]["models"]
    for mid in pc.PROVIDERS_CATALOG["9router"]["models"]:
        assert not md.is_dead_model_or_variant(mid), mid


# ---------------------------------------------------------------------------
# DB defaults live + sanitasi jalur tulis
# ---------------------------------------------------------------------------


def test_db_defaults_live_and_dead_model_sanitized(tmp_path, monkeypatch):
    db_file = tmp_path / "audit_models.db"
    monkeypatch.setenv("ALFA_DB_PATH", str(db_file))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-audit-key-12345")

    from alfa.core import database
    from alfa.core.db import connection

    connection.init_db_sync()

    conn = sqlite3.connect(str(db_file))
    try:
        conn.execute("INSERT INTO user_settings (user_id) VALUES (4242)")
        row = conn.execute(
            "SELECT model_name FROM user_settings WHERE user_id = 4242"
        ).fetchone()
        assert row and row[0] == md.DEFAULT_GEMINI_MODEL

        key_models = [
            r[0]
            for r in conn.execute("SELECT default_model FROM api_keys").fetchall()
            if r[0]
        ]
        assert key_models
        assert all(not md.is_dead_model(m) for m in key_models)
    finally:
        conn.close()

    agents = database.list_custom_agents_sync()
    assert agents
    assert all(not md.is_dead_model(a["model"]) for a in agents)

    added = database.add_custom_agent_sync(
        name="Audit Agent",
        role="Tester",
        persona="Tester persona",
        system_instruction="Test instruksi",
    )
    assert added["status"] == "success"
    listed = {a["name"]: a for a in database.list_custom_agents_sync()}
    assert listed["Audit Agent"]["model"] == md.DEFAULT_GEMINI_MODEL

    # add_api_key_sync tetap menerima nilai lama (kompat tes lama), tetapi
    # aktivasi/main brain model wajib menyaring model mati.
    dead_key = database.add_api_key_sync(
        name="Dead Key", provider="gemini", api_key="dummy-dead-key-12345",
        default_model="gemini-3.6-flash",
    )
    assert dead_key["status"] == "success"
    key_id = dead_key["id"]

    act = database.activate_api_key_sync(key_id)
    assert act["status"] == "success"
    assert database.get_main_brain_model() == md.DEFAULT_GEMINI_MODEL

    act_custom = database.activate_api_key_sync(key_id, custom_model="m1")
    assert act_custom["status"] == "success"
    assert database.get_main_brain_model() == md.DEFAULT_GEMINI_MODEL

    database.set_main_brain_model("gemini-3.7-flash")
    assert database.get_main_brain_model() == md.DEFAULT_GEMINI_MODEL

    database.set_main_brain_model("gemini-3.5-flash")
    assert database.get_main_brain_model() == "gemini-3.5-flash"

    assert database.update_api_key_model(key_id, "gemini-3.6-flash") is False
    assert database.update_api_key_model(key_id, "gemini-3.8-flash") is True

    bad_update = database.update_custom_agent_sync(
        added["id"], {"model": "gemini-2.5-flash"}
    )
    assert bad_update["status"] == "error"


# ---------------------------------------------------------------------------
# bot.config sanitasi model mati dari override/active key/env fallback
# ---------------------------------------------------------------------------


def test_bot_config_sanitizes_dead_main_brain_model(monkeypatch):
    from alfa.bot import config as bot_config

    assert bot_config.GEMINI_MODEL == md.DEFAULT_GEMINI_MODEL

    monkeypatch.setattr(bot_config.database, "get_main_brain_model", lambda: "gemini-3.6-flash")
    monkeypatch.setattr(bot_config.database, "get_main_brain_key_id", lambda: 7)
    monkeypatch.setattr(
        bot_config.database,
        "get_api_key_by_id_sync",
        lambda key_id: {"provider": "gemini"},
    )
    assert bot_config._main_brain_gemini_model() == md.DEFAULT_GEMINI_MODEL

    monkeypatch.setattr(bot_config.database, "get_main_brain_model", lambda: "")
    monkeypatch.setattr(
        bot_config.database,
        "get_active_api_key_sync",
        lambda provider: {"default_model": "gemini-3.7-flash"},
    )
    assert bot_config._main_brain_gemini_model() == md.DEFAULT_GEMINI_MODEL


# ---------------------------------------------------------------------------
# Label & metadata jujur: neuro-symbolic, dreaming, temporal graphrag
# ---------------------------------------------------------------------------


def test_neuro_symbolic_metadata_and_audit_only(tmp_path):
    from alfa.core.apex import neuro_symbolic as ns

    res = ns.verify_and_prove_response(
        user_prompt="Berapa total tiang Lahat?",
        reply_text="Total bersih adalah 145 batang untuk cluster Lahat.",
    )
    assert res["is_valid"] is False
    assert "160 batang" in res["corrected_reply"]
    assert res["verification_scope"] == "arithmetic_ast_and_configured_domain_invariants_only"
    assert res["zero_hallucination_guarantee"] is False

    empty = ns.verify_and_prove_response("prompt", "")
    assert empty["is_valid"] is True
    assert empty["verification_scope"] == "arithmetic_ast_and_configured_domain_invariants_only"
    assert empty["zero_hallucination_guarantee"] is False

    audit = ns.sync_symbolic_constraints_from_master_ledgers(workspace_dir=str(tmp_path))
    assert audit["status"] == "success"
    assert audit["constraints_updated"] is False
    assert audit["audit_only"] is True

    assert "0% numerical/logical hallucination" not in (ns.__doc__ or "")


def test_dreaming_compiler_metadata_and_fastpath(tmp_path, monkeypatch):
    monkeypatch.setenv("ALFA_DB_PATH", str(tmp_path / "dream.db"))
    monkeypatch.delenv("DATABASE_URL", raising=False)

    from alfa.core.apex import dreaming_compiler as dc

    try:
        cycle = dc.run_idle_dreaming_cycle(force=True)
        assert cycle["status"] == "success"
        assert cycle["compiler_method"] == "regex_fastpath"
        assert cycle["is_neural_ml"] is False
        assert cycle["tokens_saved_are_estimate"] is True

        hit = dc.try_execute_compiled_fastpath("berapa total tiang bersih lahat?")
        assert hit is not None
        assert "160 Batang" in hit["response"]
        assert hit["method"] == "regex_fastpath"

        metrics = dc.get_dreaming_metrics()
        assert metrics["compiler_method"] == "regex_fastpath"
        assert metrics["is_neural_ml"] is False
        assert metrics["saved_tokens_are_estimate"] is True
    finally:
        # Paksa eksekusi berikutnya memuat ulang cache dari DB aktif (cache
        # global tidak di-key per path DB; jangan bocorkan ke tes lain).
        dc._LOADED_FP_VERSION = -1
        dc._RUST_FASTPATH_ENGINE = None
        dc._CACHED_FP_ROWS = []


def test_temporal_graphrag_metadata_and_prompt(tmp_path, monkeypatch):
    monkeypatch.setenv("ALFA_DB_PATH", str(tmp_path / "graph.db"))
    monkeypatch.delenv("DATABASE_URL", raising=False)

    from alfa.core.apex import temporal_graphrag as tg

    tg.init_graphrag_tables()
    tg.upsert_graph_entity("PROJECT_QUANTUM", "SYSTEM", "Quantum mesh")
    tg.upsert_graph_entity("RUST_CORE", "COMPONENT", "Native accelerator")
    tg.upsert_graph_relation("PROJECT_QUANTUM", "USES", "RUST_CORE")

    res = tg.query_temporal_graphrag("PROJECT_QUANTUM")
    assert res["retrieval_method"] == "token_match_bfs"
    assert res["temporal_filter_applied"] is False
    assert res["matched_entities"]

    empty = tg.query_temporal_graphrag("!!")
    assert empty["retrieval_method"] == "token_match_bfs"
    assert empty["temporal_filter_applied"] is False

    prompt = tg.format_temporal_graphrag_prompt("PROJECT_QUANTUM")
    assert "TEMPORAL GRAPHRAG" in prompt
    assert "PROJECT_QUANTUM" in prompt
    assert tg.format_temporal_graphrag_prompt("") == ""


# ---------------------------------------------------------------------------
# Memory vector: fallback leksikal berlabel jujur
# ---------------------------------------------------------------------------


def test_vector_fallback_labels_and_model(monkeypatch):
    from alfa.memory import vector

    reranked = vector.rerank_results(
        "gamma",
        [
            {
                "chunk_text": "alpha",
                "doc_title": "beta",
                "similarity_score": 0.1,
                "hybrid_score": 0.1,
            }
        ],
        top_k=1,
    )
    assert reranked[0]["match_reasons"] == ["Similarity match (vector/lexical)"]

    vector._clear_embedding_model_cache()
    monkeypatch.setenv("ALFA_LOCAL_FIRST", "strict")
    monkeypatch.setenv("ALFA_EMBED_BACKEND", "auto")
    monkeypatch.delenv("ALFA_OLLAMA_EMBED_MODEL", raising=False)
    monkeypatch.setattr(
        vector, "_attempt_local_library_embedding", lambda *a, **k: None
    )
    vec, model, dim = vector.get_text_embedding_with_meta("rahasia lokal", dim=16)
    assert model == "local-subword-bm25"
    assert len(vec) == 16
    assert dim == 16


# ---------------------------------------------------------------------------
# Label /apex, seed fast-path, dan docstring jujur
# ---------------------------------------------------------------------------


def test_apex_command_label_honest_and_preserves_contract(monkeypatch):
    from alfa.bot.advanced_commands import commands as ac
    from alfa.core import apex

    sent: list[str] = []

    async def fake_send(context, chat_id, text, **kwargs):
        sent.append(text)

    monkeypatch.setattr(ac, "safe_send_message", fake_send)
    monkeypatch.setattr(ac, "is_authorized", lambda uid: True)
    monkeypatch.setattr(apex, "run_autonomous_apex_maintenance", lambda force=False: {})
    monkeypatch.setattr(
        apex,
        "get_apex_full_status",
        lambda: {
            "autonomy_level": "Level 5+ (label internal)",
            "governor": {"governor_mode": "TURBO"},
            "dreaming": {},
            "world_model": {},
            "canary_evolution": {},
            "learning_loop": {},
            "cloud_rescue_vault": {},
            "symbolic_ledgers": {},
            "temporal_graphrag": {},
            "software_factory": {},
            "computer_use": {},
        },
    )

    update: Any = SimpleNamespace(
        effective_user=SimpleNamespace(id=1),
        effective_chat=SimpleNamespace(id=2),
    )
    context: Any = SimpleNamespace()
    asyncio.run(ac.apex_command(update, context))

    text = "\n".join(sent)
    assert "COGNITIVE APEX" in text
    assert "wa-sheets-bot" in text
    assert "SCOPE TERBATAS" in text
    assert "Neural ML" in text
    assert "Token-Match BFS" in text


def test_fastpath_seeds_and_docstrings_are_honest():
    from alfa.config.domain import FASTPATH_SEEDS
    from alfa.core.apex import cloud_rescue, maintenance_daemon
    from alfa.core.apex.software_factory import _build

    assert "160 Batang" in FASTPATH_SEEDS[0][2]
    assert "27 Batang" in FASTPATH_SEEDS[1][2]
    for seed in FASTPATH_SEEDS:
        template = seed[2]
        assert "Verified Symbolic Fast-Path" not in template
        assert "terverifikasi Neuro-Symbolic" not in template
        assert "Template Fast-Path Statis" in template

    assert "Guarantees 0% data/media loss" not in (cloud_rescue.__doc__ or "")
    assert "100% dynamic formula integrity" not in (maintenance_daemon.__doc__ or "")
    build_doc = _build.build_and_verify_multifile_repo.__doc__ or ""
    assert "DEVIN-CLASS" not in build_doc
    assert "guaranteed zero broken state" not in build_doc
