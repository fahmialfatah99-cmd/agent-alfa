"""Tes backend embedding lokal M4: pilihan backend, cache, dan strict egress."""

from __future__ import annotations

import json
import logging
import sys
import types

import numpy as np
import pytest

from alfa.memory import vector


@pytest.fixture(autouse=True)
def _reset_cache():
    vector._clear_embedding_model_cache()
    yield
    vector._clear_embedding_model_cache()


def _fail(*_args, **_kwargs):
    raise AssertionError


def _url_fail(*_args, **_kwargs):
    raise OSError


def test_invalid_backend_falls_back_to_auto(monkeypatch, caplog):
    monkeypatch.setenv("ALFA_EMBED_BACKEND", "bukan-backend")

    with caplog.at_level(logging.WARNING, logger="VectorMemory"):
        assert vector._embedding_backend() == "auto"

    assert "tidak dikenal" in caplog.text


def test_strict_never_calls_gemini(monkeypatch, caplog):
    monkeypatch.setenv("ALFA_LOCAL_FIRST", "strict")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(
        vector, "_attempt_local_library_embedding", lambda text, **_kwargs: None
    )
    monkeypatch.setattr(vector, "_gemini_embedding", _fail)

    vec, model, dim = vector.get_text_embedding_with_meta("rahasia", dim=16)

    assert model == "local-subword-bm25"
    assert len(vec) == dim == 16


def test_strict_explicit_gemini_is_ignored(monkeypatch, caplog):
    monkeypatch.setenv("ALFA_LOCAL_FIRST", "strict")
    monkeypatch.setenv("ALFA_EMBED_BACKEND", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(vector, "_gemini_embedding", _fail)

    with caplog.at_level(logging.WARNING, logger="VectorMemory"):
        vec, model, dim = vector.get_text_embedding_with_meta("halo", dim=8)

    assert model == "local-subword-bm25"
    assert len(vec) == dim == 8
    assert "diabaikan di strict" in caplog.text


def test_ollama_model_env_used_in_auto(monkeypatch):
    monkeypatch.setenv("ALFA_LOCAL_FIRST", "off")
    monkeypatch.setenv("ALFA_OLLAMA_EMBED_MODEL", "nomic-embed-text")
    calls: list[tuple[str, str]] = []

    def _ollama(text, model, url=None):
        calls.append((text, model))
        return [0.6, 0.8], f"ollama/{model}", 2

    monkeypatch.setattr(vector, "_attempt_ollama_embedding", _ollama)
    monkeypatch.setattr(vector, "_attempt_local_library_embedding", _fail)

    vec, model, dim = vector.get_text_embedding_with_meta("halo", dim=2)

    assert vec == pytest.approx([0.6, 0.8])
    assert model == "ollama/nomic-embed-text"
    assert dim == 2
    assert calls == [("halo", "nomic-embed-text")]


def test_ollama_http_embedding_is_normalized(monkeypatch):
    payload = {"embeddings": [[3.0, 4.0]]}

    class _Response:
        def read(self):
            return json.dumps(payload).encode()

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    seen: list[object] = []

    def _urlopen(request, timeout):
        seen.append((request, timeout))
        return _Response()

    monkeypatch.setattr("urllib.request.urlopen", _urlopen)

    vec, model, dim = vector._attempt_ollama_embedding(
        "halo", "nomic-embed-text"
    )

    assert vec == pytest.approx([0.6, 0.8])
    assert model == "ollama/nomic-embed-text"
    assert dim == 2
    assert seen


def test_ollama_invalid_scheme_is_rejected(monkeypatch):
    monkeypatch.setattr("urllib.request.urlopen", _fail)

    assert (
        vector._attempt_ollama_embedding(
            "halo", "m", url="file:///etc/passwd"
        )
        is None
    )


def test_ollama_failure_returns_none(monkeypatch):
    monkeypatch.setattr("urllib.request.urlopen", _url_fail)

    assert vector._attempt_ollama_embedding("halo", "m") is None


def test_fastembed_model_is_loaded_once(monkeypatch):
    calls: list[str] = []
    fake = types.ModuleType("fastembed")

    class TextEmbedding:
        def __init__(self, model_name=None):
            calls.append(model_name)
            self.model_name = model_name

        def embed(self, _texts):
            yield np.array([3.0, 4.0], dtype=np.float32)

    fake.TextEmbedding = TextEmbedding
    monkeypatch.setitem(sys.modules, "fastembed", fake)

    first = vector._attempt_local_library_embedding("satu")
    second = vector._attempt_local_library_embedding("dua")

    assert first is not None and second is not None
    assert calls == [vector._FASTEMBED_MODEL]


def test_strict_skips_fastembed_without_cache(monkeypatch):
    called: list[str] = []
    fake = types.ModuleType("fastembed")

    class TextEmbedding:
        def __init__(self, model_name=None):
            called.append(model_name)

    fake.TextEmbedding = TextEmbedding
    monkeypatch.setitem(sys.modules, "fastembed", fake)
    monkeypatch.setattr(vector, "_fastembed_model_cached", lambda _name: False)
    monkeypatch.setattr(
        vector, "_sentence_transformer_cached", lambda _name: False
    )

    assert vector._attempt_local_library_embedding("halo", strict=True) is None
    assert called == []


def test_strict_loads_fastembed_when_cache_exists(monkeypatch):
    fake = types.ModuleType("fastembed")

    class TextEmbedding:
        def __init__(self, model_name=None):
            self.model_name = model_name

        def embed(self, _texts):
            yield np.array([0.0, 2.0], dtype=np.float32)

    fake.TextEmbedding = TextEmbedding
    monkeypatch.setitem(sys.modules, "fastembed", fake)
    monkeypatch.setattr(vector, "_fastembed_model_cached", lambda _name: True)

    out = vector._attempt_local_library_embedding("halo", strict=True)

    assert out is not None
    assert out[0] == pytest.approx([0.0, 1.0])


def test_explicit_gemini_backend_logs_cloud_fallback_in_prefer(
    monkeypatch, caplog
):
    monkeypatch.setenv("ALFA_LOCAL_FIRST", "prefer")
    monkeypatch.setenv("ALFA_EMBED_BACKEND", "gemini")
    monkeypatch.setattr(
        vector,
        "_gemini_embedding",
        lambda _text, _dim: ([1.0, 0.0], "gemini-embedding-001", 2),
    )

    with caplog.at_level(logging.INFO, logger="VectorMemory"):
        _, model, _ = vector.get_text_embedding_with_meta("halo", dim=2)

    assert model == "gemini-embedding-001"
    assert "local_first_cloud_fallback kind=embedding" in caplog.text


def test_auto_prefer_logs_cloud_fallback(monkeypatch, caplog):
    monkeypatch.setenv("ALFA_LOCAL_FIRST", "prefer")
    monkeypatch.setenv("ALFA_EMBED_BACKEND", "auto")
    monkeypatch.setattr(
        vector, "_attempt_local_library_embedding", lambda text, **_kwargs: None
    )
    monkeypatch.setattr(
        vector,
        "_gemini_embedding",
        lambda _text, _dim: ([1.0, 0.0], "gemini-embedding-001", 2),
    )

    with caplog.at_level(logging.INFO, logger="VectorMemory"):
        _, model, _ = vector.get_text_embedding_with_meta("halo", dim=2)

    assert model == "gemini-embedding-001"
    assert "local_first_cloud_fallback kind=embedding" in caplog.text


def test_explicit_subword_backend(monkeypatch):
    monkeypatch.setenv("ALFA_EMBED_BACKEND", "subword")
    monkeypatch.setattr(vector, "_attempt_ollama_embedding", _fail)
    monkeypatch.setattr(vector, "_attempt_local_library_embedding", _fail)
    monkeypatch.setattr(vector, "_gemini_embedding", _fail)

    vec, model, dim = vector.get_text_embedding_with_meta("halo", dim=12)

    assert model == "local-subword-bm25"
    assert len(vec) == dim == 12
