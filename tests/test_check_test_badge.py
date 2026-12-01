"""Tes untuk scripts/check_test_badge.py."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "check_test_badge", ROOT / "scripts" / "check_test_badge.py"
)
assert SPEC is not None and SPEC.loader is not None
badge = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(badge)

SAMPLE = """\
![Tests](https://img.shields.io/badge/Tests-3370%20Collected-brightgreen)

| Test | **3370 collected** | `pytest --collect-only -q` |
"""


def test_parse_collected_from_pytest_output():
    assert badge.parse_collected("3370 tests collected in 4.37s") == 3370


def test_parse_collected_rejects_unknown_output():
    with pytest.raises(ValueError):
        badge.parse_collected("tidak ada ringkasan")


def test_check_readme_accepts_matching_count():
    assert badge.check_readme(SAMPLE, 3370) == []


def test_check_readme_reports_badge_and_table_mismatch():
    problems = badge.check_readme(SAMPLE, 3371)
    assert len(problems) == 2
    assert "badge=3370" in problems[0]
    assert "tabel=3370" in problems[1]


def test_update_readme_replaces_both_counts():
    updated = badge.update_readme(SAMPLE, 3400)
    assert "Tests-3400%20Collected" in updated
    assert "**3400 collected**" in updated
    assert "3370" not in updated


def test_update_readme_rejects_unknown_format():
    with pytest.raises(ValueError):
        badge.update_readme("README tanpa badge", 3370)
