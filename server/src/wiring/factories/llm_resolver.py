"""
LLM resolver composition.

Builds the LLMResolver with all configured providers (Groq, local).
Split out from factories/clients.py so provider wiring can grow
(new providers, retries, health checks) without bloating the client
composition entrypoint.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from adapters.clients.llm.groq import GroqClient
from adapters.clients.llm.local import LocalLLMClient, LocalLLMOptions
from adapters.clients.resolver import LLMResolver
from core.enums import LLMProviderEnum
from core.runtime_config import RuntimeConfig, current_runtime_config

if TYPE_CHECKING:
    from config.settings import Settings


def build_llm_resolver(*, settings: Settings) -> LLMResolver:
    return LLMResolver(
        clients={
            LLMProviderEnum.GROQ: GroqClient(
                api_key=settings.llm.groq_api_key,
                model=settings.llm.GROQ_MODEL,
                send_response_schema=settings.llm.GROQ_SEND_RESPONSE_SCHEMA,
            ),
            LLMProviderEnum.LOCAL: LocalLLMClient(
                base_url=settings.llm.LLM_LOCAL_BASE_URL,
                model=settings.llm.LLM_LOCAL_MODEL,
                keep_alive=settings.llm.LLM_LOCAL_KEEP_ALIVE,
                connect_timeout_seconds=settings.llm.LLM_LOCAL_CONNECT_TIMEOUT_S,
                # llm.local.* runtime settings, read on every call (and by
                # the warm-up), so a change applies without a restart.
                options=lambda: local_llm_options(
                    current_runtime_config(),
                    connect_timeout_s=settings.llm.LLM_LOCAL_CONNECT_TIMEOUT_S,
                ),
            ),
        },
        default_provider=LLMProviderEnum.GROQ,
    )


def local_llm_options(config: RuntimeConfig, *, connect_timeout_s: float | None) -> LocalLLMOptions:
    """The Ollama call options for one request's runtime config."""

    return LocalLLMOptions(
        base_url=config.local_base_url,
        model=config.local_model,
        timeout_s=config.local_timeout_s,
        connect_timeout_s=connect_timeout_s,
        num_ctx=config.local_num_ctx,
        keep_alive=config.local_keep_alive,
        think=config.local_think,
    )
