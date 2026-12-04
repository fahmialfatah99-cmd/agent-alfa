"""Kebijakan local-first ALFA (policy + diagnostik).

Modul ini adalah satu-satunya pembaca ``ALFA_LOCAL_FIRST``. Pada tahap M0
modul ini belum mengubah jalur runtime; ia menyediakan kontrak policy yang
dipakai doctor dan akan dipakai otak/embedding pada tahap berikutnya.

Mode:
    off     - perilaku lama (default)
    prefer  - utamakan model lokal bila dikonfigurasi, fallback cloud boleh
    strict  - hanya lokal untuk otak, embedding, refleksi, dan graf

Modul ini hanya memakai stdlib agar aman diimpor dari doctor/CLI.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from typing import Any, Literal

logger = logging.getLogger("Core.LocalFirst")

Mode = Literal["off", "prefer", "strict"]
Kind = Literal["brain", "embedding", "reflection", "graph"]

_MODES: frozenset[str] = frozenset({"off", "prefer", "strict"})
_KINDS: tuple[Kind, ...] = ("brain", "embedding", "reflection", "graph")
_DEFAULT_OLLAMA_URL = "http://localhost:11434/v1"
_DEFAULT_OLLAMA_MODEL = "hermes3:latest"
_warned_invalid: set[str] = set()


class _UnknownKindError(ValueError):
    """Kind local-first di luar kontrak."""

    def __init__(self, kind: str) -> None:
        super().__init__(f"kind local-first tidak dikenal: {kind!r}")


def _source(env: Mapping[str, str] | None) -> Mapping[str, str]:
    return env if env is not None else os.environ


def _text(env: Mapping[str, str] | None, key: str, default: str = "") -> str:
    raw = _source(env).get(key)
    if not isinstance(raw, str):
        return default
    value = raw.strip()
    return value or default


def _flag(env: Mapping[str, str] | None, key: str) -> bool:
    return _text(env, key).lower() in ("1", "true", "yes", "on")


def _read_mode(env: Mapping[str, str] | None = None) -> tuple[Mode, str]:
    """Return (mode, invalid_raw). Invalid raw dikembalikan untuk diagnostik."""
    raw = _text(env, "ALFA_LOCAL_FIRST", "off").lower()
    if raw in _MODES:
        return raw, ""  # type: ignore[return-value]
    if raw not in _warned_invalid:
        _warned_invalid.add(raw)
        logger.warning("ALFA_LOCAL_FIRST=%r tidak valid; memakai 'off'", raw)
    return "off", raw


def mode(env: Mapping[str, str] | None = None) -> Mode:
    """Mode policy aktif; dibaca saat dipanggil, bukan saat import."""
    return _read_mode(env)[0]


def allows_cloud(
    kind: Kind, env: Mapping[str, str] | None = None
) -> bool:
    """True bila jalur ``kind`` boleh memakai provider cloud."""
    if kind not in _KINDS:
        raise _UnknownKindError(kind)
    return mode(env) != "strict"


def use_local_brain(env: Mapping[str, str] | None = None) -> bool:
    """True bila otak utama harus memakai model lokal.

    ``strict`` selalu lokal. ``prefer`` hanya lokal bila operator mengisi
    ``ALFA_LOCAL_BRAIN_MODEL`` secara eksplisit, sehingga default tidak
    berubah saat mode ``prefer`` diaktifkan tanpa model lokal.
    """
    current = mode(env)
    if current == "strict":
        return True
    return current == "prefer" and bool(
        _text(env, "ALFA_LOCAL_BRAIN_MODEL")
    )


def local_brain_config(
    override_model: str | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Konfigurasi otak lokal dengan bentuk yang sama seperti get_main_brain()."""
    model = (
        (override_model or "").strip()
        or _text(env, "ALFA_LOCAL_BRAIN_MODEL")
        or _text(env, "OLLAMA_MODEL")
        or _DEFAULT_OLLAMA_MODEL
    )
    base_url = (
        _text(env, "ALFA_LOCAL_BRAIN_URL")
        or _text(env, "OLLAMA_BASE_URL")
        or _DEFAULT_OLLAMA_URL
    )
    return {
        "provider": "ollama",
        "api_key": "ollama",
        "model": model,
        "base_url": base_url,
        "key_id": None,
        "label": "ollama-local",
    }


def describe(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Ringkasan policy untuk doctor; tidak pernah memuat secret."""
    current, invalid = _read_mode(env)
    local = local_brain_config(env=env)
    offline = _flag(env, "ALFA_OFFLINE_MODE")
    model_explicit = bool(
        _text(env, "ALFA_LOCAL_BRAIN_MODEL") or _text(env, "OLLAMA_MODEL")
    )

    warning = ""
    if invalid:
        warning = f"ALFA_LOCAL_FIRST={invalid!r} tidak valid; dipakai 'off'"
    elif offline and current == "off":
        warning = (
            "ALFA_OFFLINE_MODE=true hanya mengganti otak; embedding/graf "
            "masih bisa memanggil cloud. Pakai ALFA_LOCAL_FIRST=strict "
            "untuk jaminan penuh."
        )

    return {
        "mode": current,
        "offline_mode": offline,
        "cloud_allowed": {
            kind: current != "strict" for kind in _KINDS
        },
        "local_brain": {
            "model": local["model"],
            "base_url": local["base_url"],
            "model_explicit": model_explicit,
        },
        "warning": warning,
    }
