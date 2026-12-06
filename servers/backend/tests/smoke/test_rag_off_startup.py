"""
Smoke test: the real app startup with RAG off never imports rag_pipeline.

main.lifespan() runs as in production (runtime settings from Postgres,
seeders, the clients, the orchestrator, user memory) with
RAG_ENABLED=false, in a fresh interpreter (this one may already have
imported rag_pipeline for other tests). Afterwards neither rag_pipeline
nor sentence-transformers is imported, and no RAG pipeline (embedding or
reranker model) was built. tests/unit/wiring/test_rag_off_imports.py is
the service-free version, with a RAG-on control.

torch/transformers are not asserted: the PII guardrail (Presidio) imports
them in both modes, unrelated to RAG.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

SERVER = Path(__file__).resolve().parents[2]

_SCRIPT = r"""
import asyncio, json, sys

import main


async def start_and_stop() -> dict:
    async with main.lifespan(main.app):
        config = main.app.state.runtime_settings.current()
        state = {
            "rag_enabled": config.rag_enabled,
            "pipeline_built": main.app.state.rag_runtime.pipeline is not None,
        }
    state["loaded"] = sorted(
        name for name in sys.modules
        if name.split(".")[0] in ("rag_pipeline", "sentence_transformers")
    )
    return state


print(json.dumps(asyncio.run(start_and_stop())))
"""


def test_startup_with_rag_off_imports_no_rag_pipeline() -> None:
    env = {**os.environ, "PYTHONPATH": str(SERVER / "src"), "RAG_ENABLED": "false"}
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT],
        capture_output=True,
        text=True,
        cwd=SERVER,
        env=env,
        timeout=600,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-4000:]
    state = json.loads(result.stdout.strip().splitlines()[-1])

    # A rag.enabled row in system_settings would win over the environment.
    assert state["rag_enabled"] is False, "rag.enabled is pinned on in system_settings"
    assert state["pipeline_built"] is False
    assert state["loaded"] == [], state["loaded"]
