"""
Unit tests: the backend uses only juris_rag's public API.

juris_rag's public API is the package itself plus juris_rag.errors,
juris_rag.ports and juris_rag.evaluation (see juris_rag's
__init__ docstring); every other module is internal. import-linter sees
juris_rag only as one external package, so this scans the backend's
source, scripts and tests for imports of anything else. Which backend
modules may import juris_rag at all is import-linter's contract
(pyproject.toml).
"""

from __future__ import annotations

import ast
from pathlib import Path

import juris_rag
import juris_rag.evaluation

SERVER = Path(__file__).resolve().parents[3]
PUBLIC = {"juris_rag", "juris_rag.errors", "juris_rag.ports", "juris_rag.evaluation"}


def _rag_imports(path: Path) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            if node.module.split(".")[0] == "juris_rag":
                found.append((node.lineno, node.module))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] == "juris_rag":
                    found.append((node.lineno, alias.name))
    return found


def test_the_backend_imports_only_juris_rags_public_modules() -> None:
    internal = [
        f"{path.relative_to(SERVER)}:{line}: {module}"
        for directory in ("src", "scripts", "tests")
        for path in sorted((SERVER / directory).rglob("*.py"))
        for line, module in _rag_imports(path)
        if module not in PUBLIC
    ]

    assert internal == []


def test_the_public_api_exports_what_it_lists() -> None:
    for module in (juris_rag, juris_rag.evaluation):
        missing = [name for name in module.__all__ if not hasattr(module, name)]
        assert missing == [], (module.__name__, missing)
