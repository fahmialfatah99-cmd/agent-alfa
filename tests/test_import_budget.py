"""Tes untuk scripts/check_import_budget.py (A0, RFC-002)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "check_import_budget", ROOT / "scripts" / "check_import_budget.py"
)
assert SPEC is not None and SPEC.loader is not None
budget = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(budget)


def test_evaluate_accepts_fast_lean_import():
    assert budget.evaluate(120.0, {"json", "sys"}, 1000.0) == []


def test_evaluate_rejects_forbidden_module():
    problems = budget.evaluate(120.0, {"telegram", "json"}, 1000.0)
    assert len(problems) == 1
    assert "telegram" in problems[0]


def test_evaluate_rejects_slow_import():
    problems = budget.evaluate(1500.0, set(), 1000.0)
    assert len(problems) == 1
    assert "melebihi batas" in problems[0]
