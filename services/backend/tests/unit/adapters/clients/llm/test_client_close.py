"""
LLM clients are closed on shutdown (review R17): each client closes its
provider SDK's HTTP client, the resolver closes every client it holds, and
the app's lifespan closes the shared resolver (close_clients()).
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

from adapters.clients.llm.groq import GroqClient
from adapters.clients.llm.local import LocalLLMClient
from adapters.clients.resolver import LLMResolver
from core.dto.clients.llm import LLMMessageDTO, LLMRequestDTO
from core.enums import LLMProviderEnum, MessageRoleEnum
from tests.unit.fixtures.adapters.credentials import StaticCredentialStore
from wiring.factories.clients import close_clients


async def test_the_groq_client_closes_its_http_client() -> None:
    client = GroqClient(credentials=StaticCredentialStore(), model="m")

    await client.aclose()

    assert client._client.is_closed()


async def test_the_local_client_closes_its_http_client() -> None:
    client = LocalLLMClient(base_url="http://localhost:11434", model="m")
    # Ollama clients are made on first use (one per base URL and timeouts).
    opened = client._client

    await client.aclose()

    assert opened._client.is_closed


async def test_the_resolver_closes_every_client_it_holds() -> None:
    groq, local = MagicMock(), MagicMock()
    groq.aclose, local.aclose = AsyncMock(), AsyncMock()
    resolver = LLMResolver(
        clients={LLMProviderEnum.GROQ: groq, LLMProviderEnum.LOCAL: local},
        default_provider=LLMProviderEnum.GROQ,
    )

    await resolver.aclose()

    groq.aclose.assert_awaited_once()
    local.aclose.assert_awaited_once()


def _closable_clients() -> MagicMock:
    clients = MagicMock()
    clients.llm_resolver.aclose = AsyncMock()
    clients.searxng_client.close = AsyncMock()
    clients.content_fetcher.close = AsyncMock()
    return clients


async def test_close_clients_closes_the_resolver_and_the_search_clients() -> None:
    clients = _closable_clients()

    await close_clients(clients)

    clients.llm_resolver.aclose.assert_awaited_once()
    clients.searxng_client.close.assert_awaited_once()
    clients.content_fetcher.close.assert_awaited_once()


async def test_one_client_failing_to_close_does_not_keep_the_others_open() -> None:
    clients = _closable_clients()
    clients.llm_resolver.aclose.side_effect = RuntimeError("boom")

    await close_clients(clients)

    clients.searxng_client.close.assert_awaited_once()
    clients.content_fetcher.close.assert_awaited_once()


async def test_the_local_client_warms_its_model_up_and_keeps_it_loaded() -> None:
    client = LocalLLMClient(base_url="http://localhost:11434", model="m", keep_alive="30m")
    client._client.generate = AsyncMock()

    await client.warm_up()

    # An empty prompt only loads the model (Ollama's documented preload).
    # The same num_ctx as real calls, so the first real call doesn't reload.
    client._client.generate.assert_awaited_once_with(
        model="m", prompt="", keep_alive="30m", options={"num_ctx": 32768}
    )


async def test_the_local_client_asks_every_call_to_keep_the_model_loaded() -> None:
    client = LocalLLMClient(base_url="http://localhost:11434", model="m", keep_alive="30m")
    client._client.chat = AsyncMock(
        return_value=MagicMock(
            message=MagicMock(content="ok"),
            prompt_eval_count=1,
            eval_count=1,
            done_reason="stop",
        )
    )

    await client.generate(
        request=LLMRequestDTO(
            messages=(LLMMessageDTO(role=MessageRoleEnum.USER, content="hi"),),
        )
    )

    assert client._client.chat.await_args.kwargs["keep_alive"] == "30m"


async def test_warm_up_is_a_no_op_for_other_clients() -> None:
    client = GroqClient(credentials=StaticCredentialStore(), model="m")

    await client.warm_up()
