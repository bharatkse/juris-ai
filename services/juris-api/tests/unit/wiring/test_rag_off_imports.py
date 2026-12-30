"""
Unit tests: with RAG off, the app never imports juris_rag.

juris_rag (and through it sentence-transformers and the embedding and
reranker models) is imported only behind the rag.enabled guard
(wiring/rag_runtime.py's build_rag_pipeline and wiring/rag_errors.py).
Everything the app composes at startup -- main's imports, the clients,
the orchestrator with every agent and tool, user memory's extraction
scheduler -- is built here with RAG off, in a fresh interpreter (another
test may already have imported juris_rag in this one), and the
interpreter's modules are checked afterwards.

A control run with RAG on shows the check sees the import when it
happens. smoke/test_rag_off_startup.py repeats the RAG-off check over the
real lifespan() against Postgres and Redis.

Not asserted: torch/transformers. The PII guardrail (Presidio, in both
modes) imports them; that is unrelated to RAG.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

SERVER = Path(__file__).resolve().parents[3]

_SCRIPT = r"""
import json, sys
from unittest.mock import MagicMock, patch

rag_enabled = sys.argv[1] == "on"

import main  # every module the app imports at startup
from config import AppSettings, Settings
from config.features import FeatureSettings
from core.enums import EnvironmentEnum
from core.runtime_config import RuntimeConfig, runtime_config_scope
from wiring.composition import create_ai_orchestrator
from wiring.factories import clients as clients_factory
from wiring.factories.user_memory import create_memory_extraction_scheduler

settings = Settings(
    app=AppSettings(ENVIRONMENT=EnvironmentEnum.TESTING),
    features=FeatureSettings(RAG_ENABLED=rag_enabled, RAG_PRELOAD=True),
)
config = RuntimeConfig(rag_enabled=rag_enabled)

with (
    patch.object(clients_factory, "build_llm_resolver"),
    patch.object(clients_factory, "build_mcp_registry"),
    patch.object(clients_factory, "build_cache"),
    patch.object(clients_factory, "build_searxng_client"),
    patch.object(clients_factory, "build_content_fetcher"),
    runtime_config_scope(config),
):
    clients = clients_factory.create_clients(settings=settings, runtime_config=config)
    create_ai_orchestrator(
        checkpointer=MagicMock(),
        run_tracker=MagicMock(),
        clients=clients,
        runtime_config=lambda: config,
    )
    create_memory_extraction_scheduler(settings=settings, clients=clients)

loaded = sorted(
    name for name in sys.modules
    if name.split(".")[0] in ("juris_rag", "sentence_transformers")
)
print(json.dumps({"loaded": loaded, "pipeline_built": clients.rag_runtime.pipeline is not None}))
"""


def _compose(mode: str) -> dict:
    env = {
        **os.environ,
        "PYTHONPATH": str(SERVER / "src"),
        "RAG_ENABLED": "true" if mode == "on" else "false",
    }
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT, mode],
        capture_output=True,
        text=True,
        cwd=SERVER,
        env=env,
        timeout=300,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-4000:]
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_with_rag_off_the_app_never_imports_juris_rag() -> None:
    composed = _compose("off")

    assert composed["loaded"] == [], composed["loaded"]
    assert composed["pipeline_built"] is False


def test_control_with_rag_on_the_pipeline_is_imported_and_built() -> None:
    composed = _compose("on")

    assert any(name == "juris_rag" for name in composed["loaded"])
    assert composed["pipeline_built"] is True
