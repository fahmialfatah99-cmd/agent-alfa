"""
Hybrid retrieval memory (dense vector + BM25) untuk ALFA Sovereign AI Bot.

Mendukung embedding dari backend yang tersedia (Ollama/fastembed/sentence-transformers/
Gemini) dengan fallback offline berupa feature-hashing subword/character n-gram
(MD5/SHA-256) plus skoring leksikal BM25. Saat fallback lokal dipakai, kemiripan
yang dihitung adalah kemiripan fitur leksikal ter-hash, BUKAN semantic embedding
neural. Modul ini juga menyediakan chunking dan ingestion dokumen.
"""

import collections
import hashlib
import json
import logging
import math
import os
import re
import sqlite3
import urllib.request
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from alfa.core import local_first
from alfa.memory.doc_parser import chunk_document_contextual, extract_document_content

try:
    import alfa_accel

    _HAS_RUST_ACCEL = getattr(alfa_accel, "is_rust_accelerated", lambda: False)()
except ImportError:
    _HAS_RUST_ACCEL = False


def is_vector_rust_accelerated() -> bool:
    """Check if Vector Math is running with native Rust acceleration."""
    return bool(_HAS_RUST_ACCEL)

logger = logging.getLogger("VectorMemory")

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DEFAULT_DB_PATH = os.getenv("ALFA_DB_PATH", os.path.join(REPO_ROOT, "agent_data.db"))
DB_PATH = DEFAULT_DB_PATH


def _resolve_db_path(custom_path: str | None = None) -> str:
    """Resolve database path, allowing callers and tests to supply an isolated DB path."""
    return custom_path if custom_path is not None else DB_PATH


_VEC_ERR = (
    sqlite3.Error,
    OSError,
    ValueError,
    RuntimeError,
    TypeError,
    KeyError,
    AttributeError,
    ImportError,
)


def init_vector_db(db_path: str | None = None):
    """Ensure vector knowledge table and indices exist in SQLite."""
    target_path = _resolve_db_path(db_path)
    conn = sqlite3.connect(target_path, timeout=10)
    try:
        try:
            conn.enable_load_extension(True)
            import sqlite_vss
            sqlite_vss.load(conn)
        except _VEC_ERR as e:
            logger.debug(f"Failed to load sqlite_vss extension: {e}")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS vector_knowledge_embeddings (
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
        """)
        # Safe schema migration for pre-existing tables lacking model/dimension
        cur = conn.execute("PRAGMA table_info(vector_knowledge_embeddings);")
        columns = [row[1] for row in cur.fetchall()]
        if "model" not in columns:
            conn.execute(
                "ALTER TABLE vector_knowledge_embeddings ADD COLUMN model TEXT DEFAULT 'gemini';"
            )
        if "dimension" not in columns:
            conn.execute(
                "ALTER TABLE vector_knowledge_embeddings ADD COLUMN dimension INTEGER DEFAULT 768;"
            )

        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_vke_user_cat ON vector_knowledge_embeddings(user_id, category);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_vke_doc ON vector_knowledge_embeddings(user_id, doc_title);"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_vke_model_dim ON vector_knowledge_embeddings(user_id, model, dimension);"
        )

        try:
            conn.execute("""
                CREATE VIRTUAL TABLE IF NOT EXISTS vector_knowledge_vss USING vss0(
                    embedding(768)
                );
            """)
        except sqlite3.Error as e:
            logger.debug(f"Failed to create vss table: {e}")

        conn.commit()
    except sqlite3.Error as e:
        logger.error(f"Failed to init vector db ({target_path}): {e}")
    finally:
        conn.close()


init_vector_db()


def _local_subword_embedding(text: str, dim: int = 768) -> list[float]:
    """
    Deterministic feature-hashing vectorizer (bukan model neural semantic):
    hash kata (MD5) + character n-gram (SHA-256) ke bucket dimensi `dim`, dengan
    positional dampening dan BM25-style term frequency saturation, lalu L2-normalize.
    Dipakai sebagai fallback offline murah; nama model tetap ``local-subword-bm25``.
    """
    if not text or not text.strip():
        return [0.0] * dim

    vec = np.zeros(dim, dtype=np.float32)
    clean_text = text.lower().strip()
    words = re.findall(r"\b\w+\b", clean_text)
    if not words:
        return [0.0] * dim

    if _HAS_RUST_ACCEL:
        try:
            return [float(x) for x in alfa_accel.subword_embedding(words, dim)]
        except (RuntimeError, TypeError, ValueError, AttributeError, NameError) as e:
            logger.debug("alfa_accel subword_embedding fallback to Python (%s)", e)

    total_words = len(words)
    word_counts = collections.Counter(words)

    # Track first seen position for positional weighting
    first_seen: dict[str, int] = {}
    for idx, w in enumerate(words):
        if w not in first_seen:
            first_seen[w] = idx

    # BM25 term frequency saturation parameters
    k1 = 1.2
    b = 0.75
    avg_len = 30.0
    len_norm = (1.0 - b) + b * (total_words / avg_len)

    # 1. Word-level hashing with BM25 TF saturation and positional weighting
    for w, count in word_counts.items():
        tf_weight = (count * (k1 + 1.0)) / (count + k1 * len_norm)
        pos = first_seen[w]
        pos_weight = 1.0 + (0.5 / (1.0 + 0.08 * pos))
        word_len_weight = math.log(max(1, len(w)) + 1.0)
        combined_weight = tf_weight * pos_weight * word_len_weight

        h = int(hashlib.md5(w.encode("utf-8")).hexdigest(), 16)  # nosec B324 - feature hashing for embeddings, not security
        bucket = h % dim
        sign = 1.0 if ((h >> 8) % 2 == 0) else -1.0
        vec[bucket] += sign * combined_weight

        # 2. Subword character n-grams with word boundary tags
        bounded_w = f"^{w}$"
        w_n = len(bounded_w)
        for n in (3, 4):
            if w_n >= n:
                for i in range(w_n - n + 1):
                    ngram = bounded_w[i : i + n]
                    h_ng = int(hashlib.sha256(ngram.encode("utf-8")).hexdigest(), 16)
                    ng_bucket = h_ng % dim
                    ng_sign = 1.0 if ((h_ng >> 8) % 2 == 0) else -1.0
                    vec[ng_bucket] += ng_sign * (0.35 * tf_weight)

    # L2 normalize to strictly unit length
    norm = np.linalg.norm(vec)
    if norm > 1e-6:
        vec = vec / norm
        return [float(x) for x in vec.tolist()]
    return [0.0] * dim


def _normalize_vector(values: Any) -> list[float] | None:
    """Normalisasi vektor apa pun menjadi unit float; ``None`` bila invalid."""
    try:
        vec: Any = np.array(values, dtype=np.float32)
    except (TypeError, ValueError):
        return None
    if vec.ndim != 1 or vec.size == 0:
        return None
    norm = float(np.linalg.norm(vec))
    if norm <= 1e-6:
        return None
    return [float(x) for x in (vec / norm).tolist()]


_FASTEMBED_MODEL = "BAAI/bge-small-en-v1.5"
_SENTENCE_TRANSFORMER_MODEL = "all-MiniLM-L6-v2"
_OLLAMA_EMBED_URL = "http://localhost:11434/api/embed"
_OLLAMA_EMBED_TIMEOUT = 5.0
_EMBED_BACKENDS = frozenset(
    {
        "auto",
        "ollama",
        "fastembed",
        "sentence-transformers",
        "gemini",
        "subword",
    }
)


@lru_cache(maxsize=2)
def _load_fastembed_model(model_name: str) -> Any:
    """Muat model fastembed sekali per proses."""
    from fastembed import TextEmbedding

    return TextEmbedding(model_name=model_name)


@lru_cache(maxsize=2)
def _load_sentence_transformer(model_name: str) -> Any:
    """Muat model sentence-transformers sekali per proses."""
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(model_name)


def _clear_embedding_model_cache() -> None:
    """Kosongkan cache model lokal (dipakai tes dan reload konfigurasi)."""
    _load_fastembed_model.cache_clear()
    _load_sentence_transformer.cache_clear()


def _fastembed_model_cached(model_name: str) -> bool:
    """True bila direktori model fastembed sudah ada di cache lokal."""
    needle = model_name.rsplit("/", 1)[-1].lower()
    roots: list[Path] = []
    custom = os.getenv("FASTEMBED_CACHE_PATH", "").strip()
    if custom:
        roots.append(Path(custom).expanduser())
    roots.append(Path.home() / ".cache" / "fastembed")
    for root in roots:
        if not root.is_dir():
            continue
        try:
            entries = list(root.iterdir())
        except OSError:
            continue
        if any(needle in entry.name.lower() for entry in entries):
            return True
    return False


def _sentence_transformer_cached(model_name: str) -> bool:
    """True bila snapshot model sentence-transformers ada di cache HF."""
    custom = (
        os.getenv("HF_HOME", "").strip()
        or os.getenv("TRANSFORMERS_CACHE", "").strip()
    )
    base = Path(custom).expanduser() if custom else Path.home() / ".cache" / "huggingface"
    hub = base if base.name == "hub" else base / "hub"
    marker = "models--" + model_name.replace("/", "--")
    return (hub / marker).is_dir()


def _attempt_local_library_embedding(
    text: str,
    *,
    strict: bool = False,
    backend: str | None = None,
) -> tuple[list[float], str, int] | None:
    """
    Attempt to use any installed local embedding library (fastembed, sentence_transformers).
    Returns (normalized_vector, model_name, dimension) if successful, or None.

    ``strict=True`` hanya memakai model yang sudah ada di cache lokal agar tidak
    ada unduhan/egress tersembunyi. ``backend`` memaksa satu pustaka saja.
    """
    # 1. FastEmbed
    if backend in (None, "fastembed"):
        if not strict or _fastembed_model_cached(_FASTEMBED_MODEL):
            try:
                fe_model = _load_fastembed_model(_FASTEMBED_MODEL)
                embeddings = list(fe_model.embed([text]))
                if embeddings:
                    vec = _normalize_vector(embeddings[0])
                    if vec is not None:
                        return (
                            vec,
                            f"fastembed/{_FASTEMBED_MODEL}",
                            len(vec),
                        )
            except _VEC_ERR:
                pass

    # 2. Sentence Transformers
    if backend in (None, "sentence-transformers"):
        if not strict or _sentence_transformer_cached(_SENTENCE_TRANSFORMER_MODEL):
            try:
                st_model = _load_sentence_transformer(_SENTENCE_TRANSFORMER_MODEL)
                vec = _normalize_vector(st_model.encode(text))
                if vec is not None:
                    return (
                        vec,
                        f"sentence-transformers/{_SENTENCE_TRANSFORMER_MODEL}",
                        len(vec),
                    )
            except _VEC_ERR:
                pass

    return None


def _attempt_ollama_embedding(
    text: str, model: str, url: str | None = None
) -> tuple[list[float], str, int] | None:
    """Embedding via endpoint Ollama ``/api/embed``; ``None`` bila gagal."""
    if not model:
        return None
    endpoint = (
        (url or "").strip()
        or os.getenv("ALFA_OLLAMA_EMBED_URL", "").strip()
        or _OLLAMA_EMBED_URL
    )
    if not endpoint.startswith(("http://", "https://")):
        return None
    payload = json.dumps({"model": model, "input": text}).encode("utf-8")
    request = urllib.request.Request(
        endpoint,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(  # nosec B310 - endpoint lokal/operator
            request, timeout=_OLLAMA_EMBED_TIMEOUT
        ) as response:
            data = json.loads(response.read().decode("utf-8"))
    except _VEC_ERR:
        return None
    if not isinstance(data, dict):
        return None
    embeddings = data.get("embeddings")
    if isinstance(embeddings, list) and embeddings:
        raw = embeddings[0]
    else:
        raw = data.get("embedding")
    vec = _normalize_vector(raw) if raw is not None else None
    if vec is None:
        return None
    return vec, f"ollama/{model}", len(vec)


def _gemini_embedding(
    text: str, dim: int
) -> tuple[list[float], str, int] | None:
    """Embedding Gemini; ``None`` bila kunci tidak ada atau panggilan gagal."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key or api_key == "your_gemini_api_key_here":
        return None
    try:
        from google import genai

        client = genai.Client(api_key=api_key)
        kwargs: dict[str, Any] = {"model": "gemini-embedding-001", "contents": text}
        if dim and dim > 0:
            try:
                from google.genai import types

                kwargs["config"] = types.EmbedContentConfig(
                    output_dimensionality=dim
                )
            except _VEC_ERR:
                pass

        resp: Any = client.models.embed_content(**kwargs)
        raw_vals = None
        if hasattr(resp, "embedding") and hasattr(resp.embedding, "values"):
            raw_vals = resp.embedding.values
        elif hasattr(resp, "embeddings") and resp.embeddings and len(resp.embeddings) > 0:
            raw_vals = resp.embeddings[0].values

        if raw_vals is not None:
            vec: Any = np.array(raw_vals, dtype=np.float32)
            if dim and dim > 0 and len(vec) != dim:
                if len(vec) > dim:
                    vec = vec[:dim]
                else:
                    vec = np.pad(vec, (0, dim - len(vec)), "constant")
            norm = float(np.linalg.norm(vec))
            if norm > 1e-6:
                vec = vec / norm
            return [float(x) for x in vec.tolist()], "gemini-embedding-001", len(vec)
    except Exception as e:
        logger.debug(f"Gemini embedding API fallback to local vectorizer: {e}")
    return None


def _embedding_backend() -> str:
    """Backend embedding aktif dari ``ALFA_EMBED_BACKEND`` (default auto)."""
    raw = os.getenv("ALFA_EMBED_BACKEND", "auto").strip().lower().replace("_", "-")
    if raw not in _EMBED_BACKENDS:
        logger.warning(
            "ALFA_EMBED_BACKEND=%r tidak dikenal; memakai 'auto'", raw
        )
        return "auto"
    return raw


def get_text_embedding_with_meta(
    text: str, dim: int = 768
) -> tuple[list[float], str, int]:
    """
    Generate vector embedding along with its model identifier and dimension.
    Returns (vector, model_name, dimension).

    Urutan ``auto``: Ollama (bila model diisi) -> fastembed -> sentence-transformers
    -> Gemini (bila diizinkan policy) -> subword. ``strict`` tidak pernah
    memanggil Gemini dan tidak mengunduh model lokal saat runtime.
    """
    backend = _embedding_backend()
    policy = local_first.mode()
    strict = policy == "strict"
    cloud_allowed = local_first.allows_cloud("embedding")

    if backend == "gemini" and not cloud_allowed:
        logger.warning(
            "ALFA_EMBED_BACKEND=gemini diabaikan di strict; memakai subword"
        )
        backend = "subword"

    if backend == "auto":
        ollama_model = os.getenv("ALFA_OLLAMA_EMBED_MODEL", "").strip()
        if ollama_model:
            res = _attempt_ollama_embedding(text, ollama_model)
            if res is not None:
                return res
        res = _attempt_local_library_embedding(text, strict=strict)
        if res is not None:
            return res
        if cloud_allowed:
            res = _gemini_embedding(text, dim)
            if res is not None:
                if policy == "prefer":
                    logger.info("local_first_cloud_fallback kind=embedding")
                return res
        subword_vec = _local_subword_embedding(text, dim=dim)
        return subword_vec, "local-subword-bm25", dim

    if backend == "ollama":
        ollama_model = os.getenv("ALFA_OLLAMA_EMBED_MODEL", "").strip()
        if ollama_model:
            res = _attempt_ollama_embedding(text, ollama_model)
            if res is not None:
                return res
        logger.warning("embedding Ollama tidak tersedia; memakai subword")
    elif backend in ("fastembed", "sentence-transformers"):
        res = _attempt_local_library_embedding(
            text, strict=strict, backend=backend
        )
        if res is not None:
            return res
        logger.warning("embedding %s tidak tersedia; memakai subword", backend)
    elif backend == "gemini":
        res = _gemini_embedding(text, dim)
        if res is not None:
            if policy == "prefer":
                logger.info("local_first_cloud_fallback kind=embedding")
            return res
        logger.warning("embedding Gemini gagal; memakai subword")

    subword_vec = _local_subword_embedding(text, dim=dim)
    return subword_vec, "local-subword-bm25", dim


def get_text_embedding(text: str, dim: int = 768) -> list[float]:
    """
    Generate vector embedding using backend policy (``ALFA_EMBED_BACKEND``):
    1. Ollama lokal bila ``ALFA_OLLAMA_EMBED_MODEL`` diisi.
    2. Local embedding library if available (fastembed / sentence_transformers).
    3. Gemini API (gemini-embedding-001) if allowed and API key is present.
    4. Fallback offline: feature-hashing subword/BM25 (leksikal ter-hash, bukan neural).
    """
    vec, _model, _dim = get_text_embedding_with_meta(text, dim=dim)
    return vec


# API alias
get_embedding = get_text_embedding


def _are_models_compatible(
    model_a: str | None, model_b: str | None, dim_a: int, dim_b: int
) -> bool:
    """Check if two embedding models and dimensions are compatible for cosine similarity."""
    if dim_a != dim_b:
        return False
    if not model_a or not model_b:
        return True
    norm_a = model_a.lower().strip()
    norm_b = model_b.lower().strip()
    if norm_a == norm_b:
        return True
    if ("subword" in norm_a or norm_a == "local") and (
        "subword" in norm_b or norm_b == "local"
    ):
        return True
    if "gemini" in norm_a and "gemini" in norm_b:
        return True
    if "fastembed" in norm_a and "fastembed" in norm_b:
        return True
    return False


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Compute cosine similarity between two float vectors with safe dimension alignment."""
    if not vec_a or not vec_b:
        return 0.0

    if _HAS_RUST_ACCEL:
        try:
            return float(alfa_accel.cosine_similarity(vec_a, vec_b))
        except (RuntimeError, TypeError, ValueError, AttributeError, NameError) as e:
            logger.debug("alfa_accel cosine_similarity fallback to NumPy (%s)", e)

    a: Any = np.array(vec_a, dtype=np.float32)
    b: Any = np.array(vec_b, dtype=np.float32)
    if a.shape[0] != b.shape[0]:
        target_dim = max(a.shape[0], b.shape[0])
        if a.shape[0] < target_dim:
            a = np.pad(a, (0, target_dim - a.shape[0]), "constant")
        if b.shape[0] < target_dim:
            b = np.pad(b, (0, target_dim - b.shape[0]), "constant")
    dot = float(np.dot(a, b))
    norm_a = float(np.linalg.norm(a))
    norm_b = float(np.linalg.norm(b))
    if norm_a < 1e-6 or norm_b < 1e-6:
        return 0.0
    return float(dot / (norm_a * norm_b))


def chunk_text(text: str, chunk_size: int = 400, overlap: int = 50) -> list[str]:
    """
    Splits text into chunks preserving sentence and paragraph boundaries.
    """
    paragraphs = [p.strip() for p in text.split("\n") if p.strip()]
    if not paragraphs:
        return []

    chunks = []
    current_chunk: list[str] = []
    current_len = 0

    for p in paragraphs:
        p_len = len(p)
        if current_len + p_len > chunk_size and current_chunk:
            chunks.append("\n".join(current_chunk))
            if overlap > 0 and len(current_chunk) > 1:
                current_chunk = [current_chunk[-1], p]
                current_len = len(current_chunk[0]) + p_len
            else:
                current_chunk = [p]
                current_len = p_len
        else:
            current_chunk.append(p)
            current_len += p_len + 1

    if current_chunk:
        chunks.append("\n".join(current_chunk))

    return chunks


def ingest_document(
    user_id: int,
    title: str,
    content_or_path: str,
    category: str = "general",
    db_path: str | None = None,
) -> dict[str, Any]:
    """
    Ingest a document (raw text or file path like .txt, .md, .pdf, .py, .csv, .json)
    into the vector database with chunking and embeddings.
    """
    target_db = _resolve_db_path(db_path)
    init_vector_db(target_db)
    source_type = "text"
    # Check if content_or_path is an existing file
    if os.path.isfile(content_or_path):
        text_content, source_type = extract_document_content(content_or_path)
    else:
        text_content = content_or_path.strip()

    if not text_content:
        return {"status": "error", "message": "Konten dokumen kosong."}

    # Contextual chunking (mempertahankan heading Markdown, tabel, breadcrumb)
    chunks = chunk_document_contextual(
        text_content, doc_title=title, chunk_size=500, overlap=60
    )
    if not chunks:
        chunks = chunk_text(text_content, chunk_size=500, overlap=60)
    if not chunks:
        chunks = [text_content[:1000]]

    # Reindex atomically in a single transaction: delete old chunks and insert
    # new ones together so a failure never leaves the document half-deleted.
    saved_count = 0
    conn = sqlite3.connect(target_db, timeout=10)
    try:
        conn.execute(
            "DELETE FROM vector_knowledge_embeddings WHERE user_id = ? AND doc_title = ?",
            (user_id, title),
        )
        for idx, chunk in enumerate(chunks):
            emb, emb_model, emb_dim = get_text_embedding_with_meta(chunk)
            cursor = conn.execute(
                """
                INSERT INTO vector_knowledge_embeddings
                (user_id, doc_title, chunk_index, chunk_text, embedding_json, category, source_type, char_count, model, dimension, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            """,
                (
                    user_id,
                    title,
                    idx,
                    chunk,
                    json.dumps(emb),
                    category,
                    source_type,
                    len(chunk),
                    emb_model,
                    emb_dim,
                ),
            )
            row_id = cursor.lastrowid
            try:
                if emb_dim == 768:
                    conn.execute("INSERT INTO vector_knowledge_vss(rowid, embedding) VALUES (?, ?)", (row_id, json.dumps(emb)))
            except sqlite3.Error as e:
                logger.debug(f"Failed to insert into vss table: {e}")
            saved_count += 1
        conn.commit()
    except _VEC_ERR:
        conn.rollback()
        raise
    finally:
        conn.close()

    logger.info(
        f"Ingested '{title}' ({saved_count} chunks, category: {category}, model: {emb_model}) into Vector Brain for user {user_id}"
    )
    return {
        "status": "success",
        "message": f"Dokumen '{title}' berhasil diindeks ke dalam Vector Brain ({saved_count} chunks, kategori: {category})!",
        "doc_title": title,
        "total_chunks": saved_count,
        "category": category,
        "source_type": source_type,
        "total_chars": len(text_content),
    }


def _calculate_bm25_scores(corpus_texts: list[str], query: str) -> list[float]:
    """Calculate normalized BM25 scores (in [0.0, 1.0]) for a list of texts."""
    if not corpus_texts or not query.strip():
        return [0.0] * len(corpus_texts)

    if _HAS_RUST_ACCEL:
        try:
            return [float(s) for s in alfa_accel.calculate_bm25_scores(corpus_texts, query)]
        except (RuntimeError, TypeError, ValueError, AttributeError, NameError) as e:
            logger.debug("alfa_accel calculate_bm25_scores fallback to Python (%s)", e)

    q_tokens = [t.lower() for t in re.findall(r"\b\w+\b", query) if len(t) > 1]
    if not q_tokens:
        return [0.0] * len(corpus_texts)

    docs_tokens = [
        [t.lower() for t in re.findall(r"\b\w+\b", text) if len(t) > 1]
        for text in corpus_texts
    ]

    try:
        from rank_bm25 import BM25Okapi

        bm25 = BM25Okapi(docs_tokens)
        raw_scores = bm25.get_scores(q_tokens)
        max_s = (
            float(max(raw_scores))
            if len(raw_scores) and max(raw_scores) > 0
            else 1.0
        )
        return [float(max(0.0, s / max_s)) for s in raw_scores]
    except (RuntimeError, TypeError, ValueError, AttributeError, ImportError):
        q_set = set(q_tokens)
        scores = []
        for d in docs_tokens:
            d_set = set(d)
            scores.append(len(q_set & d_set) / (len(q_set) or 1))
        return scores


def rerank_results(
    query: str,
    candidates: list[dict[str, Any]],
    top_k: int = 5,
) -> list[dict[str, Any]]:
    """
    Re-rank candidates using cross-evaluation:
    - Exact full query / phrase match boost (+0.25).
    - Heading and document title match boost (+0.15).
    - Query term coverage ratio (+0.10 to +0.20).
    """
    if not candidates or not query.strip():
        return candidates[:top_k]

    q_tokens = [t.lower() for t in re.findall(r"\b\w+\b", query) if len(t) > 1]
    q_lower = query.lower().strip()
    q_set = set(q_tokens)

    reranked = []
    for c in candidates:
        text = str(c.get("chunk_text", "")).lower()
        title = str(c.get("doc_title", "")).lower()
        sim = float(c.get("similarity_score", 0.0))
        hybrid = float(c.get("hybrid_score", sim))

        reasons = []
        score_boost = 0.0

        # Exact phrase match
        if q_lower in text:
            score_boost += 0.25
            reasons.append("Exact phrase match")

        # Title match
        if any(tok in title for tok in q_tokens):
            score_boost += 0.15
            reasons.append("Title keyword match")

        # Token coverage
        found_tokens = [tok for tok in q_tokens if tok in text]
        coverage = len(found_tokens) / (len(q_set) or 1)
        if coverage > 0.7:
            score_boost += 0.20
            reasons.append(f"High keyword coverage ({int(coverage*100)}%)")
        elif coverage > 0.4:
            score_boost += 0.10
            reasons.append(f"Moderate keyword coverage ({int(coverage*100)}%)")

        final_rerank_score = round(min(1.0, 0.5 * hybrid + score_boost), 4)
        c_copy = dict(c)
        c_copy["rerank_score"] = final_rerank_score
        c_copy["match_reasons"] = reasons if reasons else ["Similarity match (vector/lexical)"]
        reranked.append(c_copy)

    # Sort primarily by rerank_score, then by similarity_score
    reranked.sort(
        key=lambda x: (x.get("rerank_score", 0.0), x.get("similarity_score", 0.0)),
        reverse=True,
    )
    return reranked[:top_k]


def semantic_search(
    user_id: int,
    query: str,
    top_k: int = 5,
    category: str | None = None,
    db_path: str | None = None,
    hybrid: bool = True,
    alpha: float = 0.65,
    rerank: bool = True,
) -> list[dict[str, Any]]:
    """
    Hybrid retrieval lintas chunk: cosine similarity vektor tersimpan + skor
    leksikal BM25 + reranking. Bila embedding fallback lokal yang dipakai,
    similarity mencerminkan fitur leksikal ter-hash, bukan model semantic neural.
    """
    target_db = _resolve_db_path(db_path)
    init_vector_db(target_db)
    if not query.strip():
        return []

    query_emb, query_model, query_dim = get_text_embedding_with_meta(query)

    conn = sqlite3.connect(target_db, timeout=10)
    try:
        try:
            conn.enable_load_extension(True)
            import sqlite_vss
            sqlite_vss.load(conn)
            vss_enabled = True
        except _VEC_ERR as e:
            vss_enabled = False
            logger.debug(f"sqlite_vss not available for search: {e}")

        conn.row_factory = sqlite3.Row

        if vss_enabled and query_dim == 768:
            try:
                count_vss = conn.execute("SELECT count(*) FROM vector_knowledge_vss").fetchone()[0]
                if count_vss > 0:
                    emb_json = json.dumps(query_emb)
                    sql = """
                        WITH vss_results AS (
                            SELECT rowid, distance
                            FROM vector_knowledge_vss
                            WHERE vss_search(embedding, ?)
                            LIMIT 100
                        )
                        SELECT v.distance, e.id, e.doc_title, e.chunk_index, e.chunk_text, e.embedding_json, e.category, e.source_type, e.created_at, e.model, e.dimension
                        FROM vss_results v
                        JOIN vector_knowledge_embeddings e ON v.rowid = e.id
                        WHERE e.user_id = ?
                    """
                    params = [emb_json, user_id]
                    if category and category.strip() and category.lower() != "all":
                        sql += " AND e.category = ?"
                        params.append(category.strip())

                    rows = conn.execute(sql, params).fetchall()

                    texts_for_bm25 = [r["chunk_text"] for r in rows]
                    bm25_scores = (
                        _calculate_bm25_scores(texts_for_bm25, query)
                        if hybrid
                        else [0.0] * len(rows)
                    )

                    scored_results = []
                    for i, r in enumerate(rows):
                        row_model = r["model"]
                        row_dim = r["dimension"]
                        if not _are_models_compatible(query_model, row_model, query_dim, row_dim):
                            continue

                        stored_emb = json.loads(r["embedding_json"])
                        sim = cosine_similarity(query_emb, stored_emb)
                        bm25_val = bm25_scores[i]
                        h_score = (
                            round(alpha * sim + (1.0 - alpha) * bm25_val, 4)
                            if hybrid
                            else round(sim, 4)
                        )

                        scored_results.append({
                            "id": r["id"],
                            "doc_title": r["doc_title"],
                            "chunk_index": r["chunk_index"],
                            "chunk_text": r["chunk_text"],
                            "similarity_score": round(sim, 4),
                            "hybrid_score": h_score,
                            "bm25_score": round(bm25_val, 4),
                            "category": r["category"],
                            "source_type": r["source_type"],
                            "model": row_model or query_model,
                            "dimension": row_dim,
                            "created_at": r["created_at"],
                        })

                    if rerank:
                        return rerank_results(query, scored_results, top_k=top_k)
                    scored_results.sort(key=lambda x: x["similarity_score"], reverse=True)
                    return scored_results[:top_k]

            except _VEC_ERR as e:
                logger.error(f"VSS search failed, falling back to brute-force: {e}")

        # Fallback to brute-force
        if category and category.strip() and category.lower() != "all":
            rows = conn.execute(
                """
                SELECT id, doc_title, chunk_index, chunk_text, embedding_json, category, source_type, created_at, model, dimension
                FROM vector_knowledge_embeddings
                WHERE user_id = ? AND category = ?
            """,
                (user_id, category.strip()),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id, doc_title, chunk_index, chunk_text, embedding_json, category, source_type, created_at, model, dimension
                FROM vector_knowledge_embeddings
                WHERE user_id = ?
            """,
                (user_id,),
            ).fetchall()
    finally:
        conn.close()

    if not rows:
        return []

    valid_rows = []
    embeddings_list = []

    for r in rows:
        try:
            row_keys = r.keys()
            row_dim = r["dimension"] if ("dimension" in row_keys and r["dimension"]) else None
            row_model = r["model"] if ("model" in row_keys and r["model"]) else None

            if row_dim is None:
                stored_emb = json.loads(r["embedding_json"])
                row_dim = len(stored_emb)
            else:
                stored_emb = None

            if not _are_models_compatible(query_model, row_model, query_dim, row_dim):
                continue

            if stored_emb is None and not _HAS_RUST_ACCEL:
                stored_emb = json.loads(r["embedding_json"])

            valid_rows.append(r)
            if stored_emb is not None:
                embeddings_list.append(stored_emb)
        except (ValueError, TypeError, KeyError) as parse_err:
            logger.debug(f"Error parsing embedding for row {r['id']}: {parse_err}")

    if not valid_rows:
        return []

    # High-Performance Acceleration: compute cosine similarities natively in Rust directly from JSON
    similarities = None
    if _HAS_RUST_ACCEL:
        try:
            raw_jsons = [r["embedding_json"] for r in valid_rows]
            similarities = alfa_accel.batch_cosine_from_json_strings(query_emb, raw_jsons)
        except Exception as e:
            logger.debug(f"Rust batch_cosine_from_json_strings fallback: {e}")
            similarities = None

    if similarities is None:
        if not embeddings_list:
            embeddings_list = [json.loads(r["embedding_json"]) for r in valid_rows]

        q_vec: Any = np.array(query_emb, dtype=np.float32)
        mat: Any = np.array(embeddings_list, dtype=np.float32)

        if mat.shape[1] != q_vec.shape[0]:
            target_dim = max(q_vec.shape[0], mat.shape[1])
            if q_vec.shape[0] < target_dim:
                q_vec = np.pad(q_vec, (0, target_dim - q_vec.shape[0]), "constant")
            if mat.shape[1] < target_dim:
                mat = np.pad(mat, ((0, 0), (0, target_dim - mat.shape[1])), "constant")

        q_norm = float(np.linalg.norm(q_vec))
        if q_norm > 1e-6:
            q_vec = q_vec / q_norm

        mat_norms: Any = np.linalg.norm(mat, axis=1)
        mat_norms[mat_norms < 1e-6] = 1.0
        mat = mat / mat_norms[:, np.newaxis]

        similarities = np.dot(mat, q_vec)

    texts_for_bm25 = [r["chunk_text"] for r in valid_rows]
    bm25_scores = (
        _calculate_bm25_scores(texts_for_bm25, query)
        if hybrid
        else [0.0] * len(valid_rows)
    )

    scored_results = []
    for i, r in enumerate(valid_rows):
        sim = float(similarities[i])
        bm25_val = bm25_scores[i]
        h_score = (
            round(alpha * sim + (1.0 - alpha) * bm25_val, 4)
            if hybrid
            else round(sim, 4)
        )
        row_keys = r.keys()
        row_dim = (
            r["dimension"]
            if ("dimension" in row_keys and r["dimension"])
            else (len(embeddings_list[i]) if embeddings_list else query_dim)
        )
        row_model = r["model"] if ("model" in row_keys and r["model"]) else None

        scored_results.append(
            {
                "id": r["id"],
                "doc_title": r["doc_title"],
                "chunk_index": r["chunk_index"],
                "chunk_text": r["chunk_text"],
                "similarity_score": round(sim, 4),
                "hybrid_score": h_score,
                "bm25_score": round(bm25_val, 4),
                "category": r["category"],
                "source_type": r["source_type"],
                "model": row_model or query_model,
                "dimension": row_dim,
                "created_at": r["created_at"],
            }
        )

    if rerank:
        return rerank_results(query, scored_results, top_k=top_k)
    scored_results.sort(key=lambda x: x["similarity_score"], reverse=True)
    return scored_results[:top_k]


def hybrid_search(
    user_id: int,
    query: str,
    top_k: int = 5,
    category: str | None = None,
    alpha: float = 0.65,
    rerank: bool = True,
    db_path: str | None = None,
) -> list[dict[str, Any]]:
    """Hybrid dense vector + sparse BM25 search with re-ranking."""
    return semantic_search(
        user_id=user_id,
        query=query,
        top_k=top_k,
        category=category,
        db_path=db_path,
        hybrid=True,
        alpha=alpha,
        rerank=rerank,
    )


def list_ingested_documents(
    user_id: int, db_path: str | None = None
) -> list[dict[str, Any]]:
    """List summary of all documents currently ingested in Vector Brain."""
    target_db = _resolve_db_path(db_path)
    init_vector_db(target_db)
    docs = []
    conn = sqlite3.connect(target_db, timeout=10)
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT doc_title, category, source_type, COUNT(*) as total_chunks, SUM(char_count) as total_chars, MAX(created_at) as last_indexed
            FROM vector_knowledge_embeddings
            WHERE user_id = ?
            GROUP BY doc_title, category, source_type
            ORDER BY last_indexed DESC
        """,
            (user_id,),
        ).fetchall()
        for r in rows:
            docs.append(
                {
                    "doc_title": r["doc_title"],
                    "category": r["category"],
                    "source_type": r["source_type"],
                    "total_chunks": r["total_chunks"],
                    "total_chars": r["total_chars"],
                    "last_indexed": r["last_indexed"],
                }
            )
    finally:
        conn.close()
    return docs


def delete_document(
    user_id: int, doc_title: str, db_path: str | None = None
) -> dict[str, Any]:
    """Delete all chunks belonging to a document title."""
    target_db = _resolve_db_path(db_path)
    init_vector_db(target_db)
    conn = sqlite3.connect(target_db, timeout=10)
    try:
        # Get ids to delete from vss
        rows = conn.execute(
            "SELECT id FROM vector_knowledge_embeddings WHERE user_id = ? AND doc_title = ?",
            (user_id, doc_title)
        ).fetchall()
        ids = [r[0] for r in rows]

        if ids:
            try:
                # Delete from VSS — placeholders are always "?" (no user input
                # interpolated), ids passed as DB-API params. nosec B608.
                placeholders = ",".join("?" for _ in ids)
                conn.execute(
                    f"DELETE FROM vector_knowledge_vss WHERE rowid IN ({placeholders})",  # nosec B608
                    ids,
                )
            except sqlite3.Error as e:
                logger.debug(f"Failed to delete from vss table: {e}")  # nosec B608

        cursor = conn.execute(
            "DELETE FROM vector_knowledge_embeddings WHERE user_id = ? AND doc_title = ?",
            (user_id, doc_title),
        )
        deleted_count = cursor.rowcount
        conn.commit()
    finally:
        conn.close()

    return {
        "status": "success",
        "message": f"Dokumen '{doc_title}' ({deleted_count} chunks) berhasil dihapus dari Vector Brain.",
        "deleted_chunks": deleted_count,
    }


def save_to_vector_memory(
    user_id: int,
    title: str,
    content: str,
    category: str = "general",
    db_path: str | None = None,
) -> dict[str, Any]:
    """Save content or note into vector memory (alias for ingest_document)."""
    return ingest_document(
        user_id=user_id,
        title=title,
        content_or_path=content,
        category=category,
        db_path=db_path,
    )


def search_vector_memory(
    user_id: int,
    query: str,
    top_k: int = 5,
    category: str | None = None,
    db_path: str | None = None,
) -> list[dict[str, Any]]:
    """Alias hybrid retrieval untuk semantic_search (dense vector + BM25/leksikal)."""
    return semantic_search(
        user_id=user_id, query=query, top_k=top_k, category=category, db_path=db_path
    )


def rebuild_vss_index(db_path: str | None = None) -> dict[str, Any]:
    """Re-index all existing embeddings into the VSS table."""
    target_db = _resolve_db_path(db_path)
    init_vector_db(target_db)
    conn = sqlite3.connect(target_db, timeout=10)
    try:
        conn.enable_load_extension(True)
        import sqlite_vss
        sqlite_vss.load(conn)
    except _VEC_ERR as e:
        return {"status": "error", "message": f"sqlite_vss not available: {e}"}

    try:
        conn.execute("DELETE FROM vector_knowledge_vss")
        rows = conn.execute("SELECT id, embedding_json, dimension FROM vector_knowledge_embeddings").fetchall()

        count = 0
        for row in rows:
            row_id, emb_json, dim = row

            if dim is None:
                emb = json.loads(emb_json)
                dim = len(emb)

            if dim != 768:
                continue

            conn.execute("INSERT INTO vector_knowledge_vss(rowid, embedding) VALUES (?, ?)", (row_id, emb_json))
            count += 1

        conn.commit()
        return {"status": "success", "message": f"Rebuilt VSS index with {count} embeddings.", "indexed_count": count}
    except _VEC_ERR as e:
        conn.rollback()
        return {"status": "error", "message": str(e)}
    finally:
        conn.close()

