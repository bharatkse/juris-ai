"""
Unit tests: the public API imports, and so does every module behind it.

The backend may use juris_rag, juris_rag.errors, juris_rag.ports and
juris_rag.evaluation (services/juris-api/tests/unit/wiring/test_rag_public_api.py
checks that it uses nothing else). Here, with only this package importable,
every name those modules list in __all__ must resolve, and every module in the
package must import, so a rename or a broken import fails this package's own
CI job rather than the backend's.
"""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

import juris_rag

PUBLIC_MODULES = ("juris_rag", "juris_rag.errors", "juris_rag.ports", "juris_rag.evaluation")
PACKAGE_DIR = Path(juris_rag.__file__).resolve().parent


def _all_modules() -> list[str]:
    names = []
    for path in sorted(PACKAGE_DIR.rglob("*.py")):
        parts = ("juris_rag", *path.relative_to(PACKAGE_DIR).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        names.append(".".join(parts))
    return names


@pytest.mark.parametrize("module_name", PUBLIC_MODULES)
def test_every_public_name_resolves(module_name: str) -> None:
    module = importlib.import_module(module_name)
    names = getattr(module, "__all__", None)
    if names is None:  # errors and ports: every public name they define
        names = [name for name in vars(module) if not name.startswith("_")]
    assert names, f"{module_name} exports nothing"

    missing = [name for name in names if getattr(module, name, None) is None]

    assert missing == []


def test_every_module_in_the_package_imports() -> None:
    names = _all_modules()
    assert "juris_rag.hybrid_retriever" in names

    failures = {}
    for name in names:
        try:
            importlib.import_module(name)
        except Exception as exc:  # report every failure, not just the first
            failures[name] = f"{type(exc).__name__}: {exc}"

    assert failures == {}
