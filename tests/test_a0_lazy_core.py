"""Tes kompatibilitas lazy import A0 (RFC-002).

Setiap probe dijalankan di subprocess bersih supaya modul yang sudah dimuat
oleh proses pytest tidak mengaburkan hasil.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _probe(code: str) -> dict:
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    lines = [line for line in proc.stdout.strip().splitlines() if line.strip()]
    assert lines, "probe tidak menghasilkan output"
    return json.loads(lines[-1])


def test_core_import_skips_cli_and_channel_dependencies():
    data = _probe(
        """
import json
import sys
import alfa.core

forbidden = sorted(
    name
    for name in ("telegram", "requests", "alfa.core.cli")
    if name in sys.modules
)
print(json.dumps({"forbidden": forbidden}))
"""
    )
    assert data["forbidden"] == []


def test_core_facades_are_still_importable():
    data = _probe(
        """
import json
from alfa.core import brain, cli, database, get_brain, permissions, runtime_ctx

print(
    json.dumps(
        {
            "cli": cli.__name__,
            "permissions": permissions.__name__,
            "brain": brain.__name__,
            "database": database.__name__,
            "runtime_ctx": runtime_ctx.__name__,
            "get_brain": callable(get_brain),
        }
    )
)
"""
    )
    assert data["cli"] == "alfa.core.cli"
    assert data["permissions"] == "alfa.core.permissions"
    assert data["brain"] == "alfa.core.brain"
    assert data["database"] == "alfa.core.database"
    assert data["runtime_ctx"] == "alfa.core.runtime_ctx"
    assert data["get_brain"] is True


def test_perm_import_skips_telegram_until_gate_is_used():
    data = _probe(
        """
import json
import sys
import alfa.core.perm

before = "telegram" in sys.modules
from alfa.core.perm import make_gate

print(json.dumps({"telegram_before": before, "make_gate": callable(make_gate)}))
"""
    )
    assert data["telegram_before"] is False
    assert data["make_gate"] is True


def test_permissions_facade_still_exports_gate_and_policy():
    data = _probe(
        """
import json
from alfa.core import permissions

print(
    json.dumps(
        {
            "risk_tier": permissions.RiskTier.__name__,
            "make_gate": callable(permissions.make_gate),
        }
    )
)
"""
    )
    assert data["risk_tier"] == "RiskTier"
    assert data["make_gate"] is True
