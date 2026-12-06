"""
Unit tests: the backend uses only rag_pipeline's public API.

rag_pipeline's public API is the package itself plus rag_pipeline.errors,
rag_pipeline.ports and rag_pipeline.evaluation (see rag_pipeline's
__init__ docstring); every other module is internal. import-linter sees
rag_pipeline only as one external package, so this scans the backend's
source, scripts and tests for imports of anything else. Which backend
modules may import rag_pipeline at all is import-linter's contract
(pyproject.toml).
"""

from __future__ import annotations

import ast
from pathlib import Path

import rag_pipeline
import rag_pipeline.evaluation

SERVER = Path(__file__).resolve().parents[3]
PUBLIC = {"rag_pipeline", "rag_pipeline.errors", "rag_pipeline.ports", "rag_pipeline.evaluation"}


def _rag_imports(path: Path) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            if node.module.split(".")[0] == "rag_pipeline":
                found.append((node.lineno, node.module))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] == "rag_pipeline":
                    found.append((node.lineno, alias.name))
    return found


def test_the_backend_imports_only_rag_pipelines_public_modules() -> None:
    internal = [
        f"{path.relative_to(SERVER)}:{line}: {module}"
        for directory in ("src", "scripts", "tests")
        for path in sorted((SERVER / directory).rglob("*.py"))
        for line, module in _rag_imports(path)
        if module not in PUBLIC
    ]

    assert internal == []


def test_the_public_api_exports_what_it_lists() -> None:
    for module in (rag_pipeline, rag_pipeline.evaluation):
        missing = [name for name in module.__all__ if not hasattr(module, name)]
        assert missing == [], (module.__name__, missing)
