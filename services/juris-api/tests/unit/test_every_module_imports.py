"""
Unit tests: every backend module imports.

An import-time error (a module moved or renamed, a missing name, a circular
import) in a module no other test happens to import would otherwise reach
CI only when that code path runs. This imports every module under src/,
found by file rather than pkgutil (which skips directories without an
__init__.py, such as core/utils), in a fresh interpreter so main's
import-time setup can't leak into other tests.

RAG on, so the modules that import juris_rag (wiring/ and the three RAG
application services) are imported too. Not imported: the Alembic
migrations directory (env.py runs migrations when imported).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

SERVER = Path(__file__).resolve().parents[2]
SRC = SERVER / "src"
SKIP_DIRS = {"migrations"}

_SCRIPT = r"""
import importlib, json, sys, traceback

failures = {}
for name in sys.argv[1:]:
    try:
        importlib.import_module(name)
    except BaseException as exc:  # SystemExit too: report it, don't die
        failures[name] = "".join(traceback.format_exception_only(type(exc), exc)).strip()
print(json.dumps(failures))
"""


def _module_names() -> list[str]:
    names = []
    for path in sorted(SRC.rglob("*.py")):
        parts = path.relative_to(SRC).with_suffix("").parts
        if SKIP_DIRS.intersection(parts) or "__pycache__" in parts:
            continue
        if parts[-1] == "__init__":
            parts = parts[:-1]
        if parts:
            names.append(".".join(parts))
    return names


def test_every_backend_module_imports() -> None:
    names = _module_names()
    assert len(names) > 300, f"found only {len(names)} modules under {SRC}"

    env = {**os.environ, "PYTHONPATH": str(SRC), "RAG_ENABLED": "true"}
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT, *names],
        capture_output=True,
        text=True,
        cwd=SERVER,
        env=env,
        timeout=300,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-4000:]
    failures = json.loads(result.stdout.strip().splitlines()[-1])

    assert failures == {}
