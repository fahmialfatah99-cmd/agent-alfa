"""Tes gate batas kernel A7 (RFC-002)."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.check_kernel_boundary import find_violations, main

ROOT = Path(__file__).resolve().parents[1]


def _write(root: Path, relative: str, content: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_repository_boundary_is_clean():
    assert find_violations(ROOT) == []


def test_detects_module_level_import(tmp_path):
    _write(tmp_path, "alfa/kernel/__init__.py", "import telegram\n")

    violations = find_violations(tmp_path)

    assert len(violations) == 1
    assert violations[0].path == "alfa/kernel/__init__.py"
    assert violations[0].line == 1
    assert violations[0].module == "telegram"


def test_detects_from_import_and_submodule(tmp_path):
    _write(
        tmp_path,
        "alfa/plugin_api/__init__.py",
        "from alfa.tools.web import search\n",
    )

    violations = find_violations(tmp_path)

    assert [violation.module for violation in violations] == ["alfa.tools.web"]


def test_detects_import_inside_try(tmp_path):
    _write(
        tmp_path,
        "alfa/kernel/__init__.py",
        "try:\n    import requests\nexcept ImportError:\n    pass\n",
    )

    violations = find_violations(tmp_path)

    assert [violation.module for violation in violations] == ["requests"]


def test_allows_nested_function_import(tmp_path):
    _write(
        tmp_path,
        "alfa/kernel/plugins.py",
        "def load():\n    import plugins\n    return plugins\n",
    )

    assert find_violations(tmp_path) == []


def test_detects_import_in_class_body(tmp_path):
    _write(
        tmp_path,
        "alfa/kernel/__init__.py",
        "class Loader:\n    import telegram\n",
    )

    violations = find_violations(tmp_path)

    assert [violation.module for violation in violations] == ["telegram"]


def test_allows_type_checking_import(tmp_path):
    _write(
        tmp_path,
        "alfa/kernel/__init__.py",
        (
            "from typing import TYPE_CHECKING\n"
            "if TYPE_CHECKING:\n"
            "    from alfa.tools import search\n"
        ),
    )

    assert find_violations(tmp_path) == []


def test_parse_error_is_a_violation(tmp_path):
    _write(tmp_path, "alfa/kernel/rusak.py", "def broken(:\n")

    violations = find_violations(tmp_path)

    assert len(violations) == 1
    assert violations[0].module.startswith("<parse-error:")


def test_cli_json_reports_ok(tmp_path, capsys):
    _write(tmp_path, "alfa/kernel/__init__.py", "import json\n")

    assert main(["--root", str(tmp_path), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["violations"] == []


def test_cli_returns_one_on_violation(tmp_path, capsys):
    _write(tmp_path, "alfa/kernel/__init__.py", "import telegram\n")

    assert main(["--root", str(tmp_path)]) == 1
    assert "telegram" in capsys.readouterr().out
