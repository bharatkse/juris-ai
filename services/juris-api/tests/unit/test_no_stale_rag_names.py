"""
Unit tests: no code or config still uses the RAG package's old names.

The RAG package was rag_pipeline (distribution rag-pipeline) in
servers/rag_pipeline, and before that the backend's own rag package. It is
now juris_rag (juris-rag) in packages/rag, and the backend lives in
services/juris-api. A leftover old name imports or resolves nothing, and
often fails only when that path runs: with RAG off, in Docker, or in one CI
job. This scans every tracked code and config file in the repository,
which the backend's tests can reach in a checkout. Markdown (history, such
as CHANGELOG.md) is not scanned.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[4]
THIS = Path(__file__).resolve()

CODE_SUFFIXES = {".py", ".toml", ".yml", ".yaml", ".sh", ".cfg", ".ini", ".lock", ".mdc"}
CODE_NAMES = {"Makefile", "Dockerfile", "Dockerfile.dockerignore", ".pre-commit-config.yaml"}

# Python imports of the old package names.
OLD_IMPORT = re.compile(
    r"^\s*(?:from\s+(?:rag_pipeline|rag)(?:\.|\s+import\b)|import\s+(?:rag_pipeline|rag)\b)",
    re.MULTILINE,
)
# The old package, distribution and directory names anywhere in code or config.
# build_rag_pipeline (a function) and rag-pipeline.mdc (a Cursor rule file) are
# not package names.
OLD_NAME = re.compile(
    r"(?<![\w-])rag_pipeline(?!\w)|(?<![\w-])rag-pipeline(?![\w-]|\.mdc)"
    r"|servers/(?:backend|rag_pipeline|tools)"
)


def _tracked_files() -> list[Path]:
    if shutil.which("git") is None or not (REPO / ".git").exists():
        pytest.skip("not a git checkout")
    out = subprocess.run(
        ["git", "ls-files", "-z"], cwd=REPO, capture_output=True, check=True
    ).stdout.decode()
    files = []
    for rel in filter(None, out.split("\0")):
        path = REPO / rel
        if rel.startswith("clients/") or path == THIS or not path.is_file():
            continue
        if path.suffix in CODE_SUFFIXES or path.name in CODE_NAMES:
            files.append(path)
    return files


def _hits(pattern: re.Pattern[str], python_only: bool) -> list[str]:
    hits = []
    for path in _tracked_files():
        if python_only and path.suffix != ".py":
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for match in pattern.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            hits.append(f"{path.relative_to(REPO)}:{line}: {match.group(0).strip()}")
    return hits


def test_no_python_file_imports_an_old_rag_package() -> None:
    assert _hits(OLD_IMPORT, python_only=True) == []


def test_no_code_or_config_names_the_old_package_or_paths() -> None:
    assert _hits(OLD_NAME, python_only=False) == []
