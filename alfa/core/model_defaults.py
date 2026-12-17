"""Single source of truth for live Gemini model defaults.

``DEAD_MODELS`` berisi model yang terbukti mati (404/503) di API — tidak boleh
dipakai sebagai default, fallback, atau katalog aktif.
"""

from __future__ import annotations

DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"

#: Model yang terbukti mati (404/503) di API — dilarang masuk default/fallback.
DEAD_MODELS = frozenset(
    {"m1", "gemini-3.6-flash", "gemini-3.7-flash", "gemini-2.5-flash"}
)

#: Prioritas model ringan (live) untuk intent LIGHT.
DEFAULT_LIGHT_MODELS = [
    "gemini-3.8-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-flash-lite-latest",
]

#: Prioritas model berat (live) untuk intent HEAVY.
DEFAULT_HEAVY_MODELS = [
    "gemini-3.8-flash",
    "gemini-3.8-pro",
    "gemini-3.5-flash",
    "gemini-flash-latest",
]

#: Rantai fallback live untuk panggilan Gemini saat model utama gagal.
FALLBACK_GEMINI_MODELS = (
    "gemini-3.8-flash",
    "gemini-3.8-flash-lite",
    "gemini-flash-latest",
    "gemini-flash-lite-latest",
    "gemini-3.5-flash",
)


def is_dead_model(model: str | None) -> bool:
    """True bila model ada di daftar mati (perbandingan eksak, case-sensitive API)."""
    return (model or "").strip() in DEAD_MODELS


def is_dead_model_or_variant(model: str | None) -> bool:
    """True untuk ID model mati maupun bentuk ber-prefix provider (mis. ``ag/gemini-3.7-flash``)."""
    clean = (model or "").strip()
    if not clean:
        return False
    return is_dead_model(clean) or is_dead_model(clean.rsplit("/", 1)[-1])


def resolve_live_model(
    model: str | None, fallback: str = DEFAULT_GEMINI_MODEL
) -> str:
    """Kembalikan nama model hidup; input kosong/mati diganti ``fallback`` live."""
    clean = (model or "").strip()
    if not clean or is_dead_model(clean):
        clean_fallback = (fallback or "").strip()
        if not clean_fallback or is_dead_model(clean_fallback):
            clean_fallback = DEFAULT_GEMINI_MODEL
        return clean_fallback
    return clean


__all__ = [
    "DEFAULT_GEMINI_MODEL",
    "DEAD_MODELS",
    "DEFAULT_LIGHT_MODELS",
    "DEFAULT_HEAVY_MODELS",
    "FALLBACK_GEMINI_MODELS",
    "is_dead_model",
    "is_dead_model_or_variant",
    "resolve_live_model",
]
