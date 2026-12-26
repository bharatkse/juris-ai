"""
LLM client resolver.

Resolves the configured LLM client for request execution.

The resolver maintains the application's configured LLM providers and
returns the appropriate client. Each request is executed by exactly one
LLM client.
"""

from __future__ import annotations

from collections.abc import Callable

from adapters.clients.llm.base import LLMClient
from adapters.clients.llm.internal import InternalLLMClient
from adapters.observability.logger import get_logger
from core.exceptions.client import ClientConfigurationError
from core.llm_models import LOCAL_PROVIDER

log = get_logger(__name__)


class LLMResolver:
    """
    Resolve configured LLM clients.
    """

    def __init__(
        self,
        *,
        clients: dict[str, LLMClient],
        default_provider: str,
        client_factory: Callable[[str, str], LLMClient] | None = None,
        internal: InternalLLMClient | None = None,
    ) -> None:
        self._clients = clients
        # The client for internal calls (judges, summarization, memory
        # extraction): the hosted one with a usable key, else local
        # (adapters/clients/llm/internal.py).
        self._internal = internal
        self._default_provider = default_provider
        # Builds a hosted client for a (provider, model) no static client
        # serves (the LLM roles, core/llm_roles.py). Built clients are kept
        # for the process's lifetime and closed with the rest.
        self._client_factory = client_factory
        self._pool: dict[tuple[str, str], LLMClient] = {}

        log.info(
            "Initialized LLM resolver with %d provider(s). Default provider: '%s'.",
            len(clients),
            default_provider,
        )

    def get(
        self,
        provider: str | None = None,
    ) -> LLMClient:
        """
        Resolve an LLM client.

        Args:
            provider:
                Provider to resolve. If omitted, the default provider
                is returned.

        Returns:
            Configured LLM client.

        Raises:
            ClientConfigurationError:
                If the provider is not configured.
        """

        provider = provider or self._default_provider

        log.debug(
            "Resolving LLM provider '%s'.",
            provider,
        )

        try:
            client = self._clients[provider]

            log.debug(
                "Resolved LLM provider '%s'.",
                provider,
            )

            return client

        except KeyError as exc:
            log.exception(
                "LLM provider '%s' is not configured.",
                provider,
            )

            raise ClientConfigurationError(
                message=(f"LLM provider '{provider}' " "is not configured."),
            ) from exc

    def internal(self) -> InternalLLMClient:
        """The client internal calls use (judges, summarization, memory extraction)."""

        if self._internal is None:
            raise ClientConfigurationError(message="No client for internal LLM calls.")
        return self._internal

    def client_for(self, provider: str, model: str) -> LLMClient:
        """
        The process-lifetime client for ``(provider, model)``.

        The static client when it already serves that model; the local
        client for any local model (Ollama takes the model per call, so
        the caller sends it as request.inference.model); otherwise one
        built by ``client_factory`` on first use and kept. Raises
        ClientConfigurationError when nothing can serve it.
        """

        static = self._clients.get(provider)
        if static is not None and (provider == LOCAL_PROVIDER or static.model == model):
            return static
        key = (provider, model)
        pooled = self._pool.get(key)
        if pooled is not None:
            return pooled
        if self._client_factory is None:
            raise ClientConfigurationError(
                message=f"No LLM client for provider '{provider}', model '{model}'."
            )
        client = self._pool[key] = self._client_factory(provider, model)
        log.info(
            "Built LLM client for a role.",
            extra={"provider": provider, "model": model},
        )
        return client

    def supports(
        self,
        provider: str,
    ) -> bool:
        """
        Return whether a provider is configured.
        """

        supported = provider in self._clients

        log.debug(
            "LLM provider '%s' supported: %s.",
            provider,
            supported,
        )

        return supported

    @property
    def default_provider(
        self,
    ) -> str:
        """
        Return the default provider.
        """

        return self._default_provider

    async def aclose(self) -> None:
        """
        Close every client this resolver holds, once, at application
        shutdown (review R17). A client that fails to close is logged and
        the rest are still closed.
        """

        clients = list(self._clients.items())
        clients += [
            (f"{provider}:{model}", client) for (provider, model), client in self._pool.items()
        ]
        for name, client in clients:
            try:
                await client.aclose()
            except Exception:
                log.exception("Failed to close LLM client '%s'.", name)
