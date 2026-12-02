"""Permission gate package: risk classifications, store, human-in-the-loop gate, and auditor.

``gate`` dan ``auditor`` dimuat lazy agar mengimpor kebijakan/capability tidak
menarik ``telegram`` (cold-start A0, RFC-002). Semua nama lama tetap dapat
diimpor dari paket ini.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

from alfa.core.perm.constants import (
    _LABELS,
    APPROVAL_TIMEOUT,
    DB_PATH,
    DEFAULT_TIER,
    FAIL_MODE,
    HIGH_TRUST_THRESHOLD,
    PERMISSION_GATE_DANGEROUS_ONLY,
    PERMISSION_GATE_ENABLED,
    PROJECT_DIR,
    REPO_ROOT,
    SAFE_TOOLS,
    TIER_MIN_EXPLICIT_APPROVALS,
    TOOL_CLASSIFICATION,
    TRUST_THRESHOLD,
    RiskTier,
)
from alfa.core.perm.store import (
    _connect,
    get_tier_trust,
    get_trust_score,
    is_always_allowed,
    list_always_allowed,
    log_permission_decision,
    save_always_allow,
    update_tier_trust,
    update_trust_score,
)

if TYPE_CHECKING:  # pragma: no cover - hanya untuk type checker
    from alfa.core.perm.auditor import (
        audit_local_host_security,
        audit_website_security,
    )
    from alfa.core.perm.gate import (
        ALLOW_ALL_GATE,
        HEADLESS_GATE,
        gate_is_interactive,
        get_tool_tier,
        handle_permission_callback,
        is_enabled,
        make_gate,
        make_headless_gate,
        request_approval,
        should_auto_approve,
        wrap_tool_for_afc,
    )

__all__ = [
    "APPROVAL_TIMEOUT",
    "ALLOW_ALL_GATE",
    "HEADLESS_GATE",
    "DB_PATH",
    "DEFAULT_TIER",
    "FAIL_MODE",
    "HIGH_TRUST_THRESHOLD",
    "PERMISSION_GATE_DANGEROUS_ONLY",
    "PERMISSION_GATE_ENABLED",
    "PROJECT_DIR",
    "REPO_ROOT",
    "RiskTier",
    "SAFE_TOOLS",
    "TIER_MIN_EXPLICIT_APPROVALS",
    "TOOL_CLASSIFICATION",
    "TRUST_THRESHOLD",
    "_LABELS",
    "_connect",
    "gate_is_interactive",
    "get_tier_trust",
    "get_trust_score",
    "is_always_allowed",
    "list_always_allowed",
    "log_permission_decision",
    "save_always_allow",
    "update_tier_trust",
    "update_trust_score",
    "get_tool_tier",
    "handle_permission_callback",
    "is_enabled",
    "make_gate",
    "make_headless_gate",
    "request_approval",
    "should_auto_approve",
    "wrap_tool_for_afc",
    "audit_local_host_security",
    "audit_website_security",
]

_LAZY_MODULES = frozenset(
    {"auditor", "capabilities", "constants", "gate", "store"}
)
_GATE_ATTRS = frozenset(
    {
        "ALLOW_ALL_GATE",
        "HEADLESS_GATE",
        "gate_is_interactive",
        "get_tool_tier",
        "handle_permission_callback",
        "is_enabled",
        "make_gate",
        "make_headless_gate",
        "request_approval",
        "should_auto_approve",
        "wrap_tool_for_afc",
    }
)
_AUDITOR_ATTRS = frozenset(
    {"audit_local_host_security", "audit_website_security"}
)


class _AttributeNotFoundError(AttributeError):
    """Atribut paket permission tidak dikenal."""

    def __init__(self, module: str, name: str) -> None:
        super().__init__(f"module {module!r} has no attribute {name!r}")


def __getattr__(name: str) -> Any:
    if name in _LAZY_MODULES:
        return importlib.import_module(f"{__name__}.{name}")
    if name in _GATE_ATTRS:
        gate = importlib.import_module(f"{__name__}.gate")
        return getattr(gate, name)
    if name in _AUDITOR_ATTRS:
        auditor = importlib.import_module(f"{__name__}.auditor")
        return getattr(auditor, name)
    raise _AttributeNotFoundError(__name__, name)


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
