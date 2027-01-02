"""
LangSmith observability configuration.

`LANGSMITH_TRACING` is the one switch, off by default. The SDK reads several
environment variables of its own (`LANGSMITH_TRACING_V2` before
`LANGSMITH_TRACING`, then the `LANGCHAIN_` names), and LangGraph traces every
run as soon as one of them is on, so both states are set explicitly here:
nothing the environment carries can turn tracing on.

When on, runs are sent with their names, timing and structure only: inputs,
outputs, metadata and error text stay here.
"""

from __future__ import annotations

import os
from typing import Any

import langsmith
from langsmith.utils import get_env_var

from adapters.observability.logger import get_logger
from config.settings import Settings

log = get_logger(__name__)

HIDDEN_ERROR = "Error text hidden."

_SWITCHES = (
    "LANGSMITH_TRACING_V2",
    "LANGSMITH_TRACING",
    "LANGCHAIN_TRACING_V2",
    "LANGCHAIN_TRACING",
)
_HIDE = ("LANGSMITH_HIDE_INPUTS", "LANGSMITH_HIDE_OUTPUTS", "LANGSMITH_HIDE_METADATA")


def _hide_error(_: dict[str, Any]) -> dict[str, Any]:
    """The SDK's only hook for error text; inputs, outputs and metadata never reach it."""

    return {"error": HIDDEN_ERROR}


def configure_langsmith(
    *,
    settings: Settings,
) -> None:
    """
    Turn LangSmith on or off from application settings, once at startup.
    """

    api_key = settings.llm.langsmith_key
    enabled = settings.llm.LANGSMITH_TRACING

    if enabled and api_key is None:
        log.warning(
            "LANGSMITH_TRACING is enabled but LANGSMITH_API_KEY is not set; tracing disabled."
        )
        enabled = False

    for name in _SWITCHES:
        os.environ[name] = "true" if enabled else "false"
    # For a client the SDK builds by itself.
    for name in _HIDE:
        os.environ[name] = "true"
    get_env_var.cache_clear()  # type: ignore[attr-defined]

    if not enabled or api_key is None:
        langsmith.configure(enabled=False, client=None)
        return

    os.environ["LANGSMITH_ENDPOINT"] = settings.llm.LANGSMITH_ENDPOINT
    os.environ["LANGSMITH_PROJECT"] = settings.llm.LANGSMITH_PROJECT
    os.environ["LANGSMITH_API_KEY"] = api_key
    get_env_var.cache_clear()  # type: ignore[attr-defined]

    langsmith.configure(
        enabled=True,
        project_name=settings.llm.LANGSMITH_PROJECT,
        client=langsmith.Client(
            api_url=settings.llm.LANGSMITH_ENDPOINT,
            api_key=api_key,
            hide_inputs=True,
            hide_outputs=True,
            hide_metadata=True,
            anonymizer=_hide_error,
        ),
    )
