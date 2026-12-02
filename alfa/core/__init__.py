"""ALFA Core Subsystems: Database, Brain, Permissions, Runtime Context, and CLI.

Import paket ini sengaja ringan. ``cli``, ``permissions``, ``brain``, dan
``database`` dimuat lazy lewat ``__getattr__`` agar ``import alfa.core`` tidak
menarik ``requests``/``telegram`` (cold-start A0, RFC-002). Semua impor lama
seperti ``from alfa.core import cli`` tetap bekerja.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

from alfa.core import runtime_ctx

if TYPE_CHECKING:  # pragma: no cover - hanya untuk type checker
    from alfa.core import brain, cli, database, permissions
    from alfa.core.brain import get_brain, get_main_brain

__all__ = [
    "brain",
    "cli",
    "database",
    "permissions",
    "runtime_ctx",
    "get_brain",
    "get_main_brain",
]

_LAZY_MODULES = frozenset({"brain", "cli", "database", "permissions"})
_LAZY_ATTRS = {
    "get_brain": "alfa.core.brain",
    "get_main_brain": "alfa.core.brain",
}


def __getattr__(name: str) -> Any:
    if name in _LAZY_MODULES:
        return importlib.import_module(f"{__name__}.{name}")
    if name in _LAZY_ATTRS:
        module = importlib.import_module(_LAZY_ATTRS[name])
        return getattr(module, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
