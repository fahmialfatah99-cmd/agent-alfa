#!/usr/bin/env python3
"""Gate batas kernel ALFA (A7, RFC-002).

Memindai impor **level-modul** di ``alfa/kernel`` dan ``alfa/plugin_api``.
Impor di dalam fungsi (lazy import) dan blok ``TYPE_CHECKING`` tidak
dihitung karena tidak dijalankan saat impor kernel.

Kegagalan berarti kernel/plugin_api mulai bergantung pada kapabilitas
(bot, tools, dashboard, swarm, memory, mcp, integrations, telegram, dll).
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCAN_DIRS = ("alfa/kernel", "alfa/plugin_api")

#: Modul yang tidak boleh diimpor kernel/plugin_api pada level modul.
FORBIDDEN_MODULES = (
    "alfa.tools",
    "alfa.bot",
    "alfa.dashboard",
    "alfa.swarm",
    "alfa.mcp",
    "alfa.memory",
    "alfa.integrations",
    "alfa.media",
    "alfa.scrapers",
    "alfa.pipelines",
    "alfa.video",
    "alfa.eval",
    "alfa.core.cli",
    "alfa.core.brain",
    "alfa.core.database",
    "telegram",
    "discord",
    "requests",
    "plugins",
)


@dataclass(frozen=True)
class Violation:
    """Satu impor level-modul yang melanggar batas kernel."""

    path: str
    line: int
    module: str


def _is_forbidden(module: str) -> bool:
    return any(
        module == root or module.startswith(f"{root}.")
        for root in FORBIDDEN_MODULES
    )


def _is_type_checking(test: ast.expr) -> bool:
    if isinstance(test, ast.Name):
        return test.id == "TYPE_CHECKING"
    return isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"


def _walk_module_level(nodes: list[ast.stmt]):
    """Hasilkan impor yang benar-benar dieksekusi saat modul diimpor."""
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, node.lineno
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                yield node.module, node.lineno
        elif isinstance(node, ast.If):
            if not _is_type_checking(node.test):
                yield from _walk_module_level(node.body)
            yield from _walk_module_level(node.orelse)
        elif isinstance(node, (ast.Try, ast.TryStar)):
            yield from _walk_module_level(node.body)
            for handler in node.handlers:
                yield from _walk_module_level(handler.body)
            yield from _walk_module_level(node.orelse)
            yield from _walk_module_level(node.finalbody)
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            yield from _walk_module_level(node.body)
        elif isinstance(node, ast.ClassDef):
            yield from _walk_module_level(node.body)
        elif isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
            yield from _walk_module_level(node.body)
            yield from _walk_module_level(node.orelse)
        elif isinstance(node, ast.Match):
            for case in node.cases:
                yield from _walk_module_level(case.body)


def find_violations(root: Path = ROOT) -> list[Violation]:
    """Kembalikan semua pelanggaran batas kernel di bawah ``root``."""
    violations: list[Violation] = []
    for relative in SCAN_DIRS:
        base = root / relative
        if not base.exists():
            continue
        for path in sorted(base.rglob("*.py")):
            display = str(path.relative_to(root))
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"))
            except (OSError, SyntaxError, UnicodeError) as exc:
                violations.append(
                    Violation(display, 0, f"<parse-error:{type(exc).__name__}>")
                )
                continue
            for module, line in _walk_module_level(tree.body):
                if _is_forbidden(module):
                    violations.append(Violation(display, line, module))
    return violations


def main(argv: list[str] | None = None) -> int:
    """Jalankan gate; return 1 bila ada pelanggaran."""
    parser = argparse.ArgumentParser(
        description="Cek batas impor kernel/plugin_api ALFA",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=ROOT,
        help="Root repositori yang dipindai (default: root skrip)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Cetak hasil sebagai JSON",
    )
    args = parser.parse_args(argv)

    violations = find_violations(args.root)
    if args.json:
        payload = {
            "ok": not violations,
            "scan": list(SCAN_DIRS),
            "violations": [asdict(violation) for violation in violations],
        }
        print(json.dumps(payload, ensure_ascii=False))
    elif violations:
        for violation in violations:
            print(
                f"{violation.path}:{violation.line}: "
                f"impor terlarang {violation.module}"
            )
    else:
        print(
            "Batas kernel OK: 0 impor kapabilitas level-modul di "
            + ", ".join(SCAN_DIRS)
        )
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
