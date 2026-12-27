"""
One provider's client, built from the provider spec as the app builds it
(adapters/clients/llm/registry.py), over a mocked HTTP transport.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any, cast

import httpx

from adapters.clients.llm.http_client import BaseLLMClient
from adapters.clients.llm.http_timeouts import LLMHTTPTimeouts
from adapters.clients.llm.registry import AdapterContext, build_client
from config.llm_providers import SPEC_FILE, load_llm_spec
from core.credentials import CredentialStore
from tests.unit.fixtures.adapters.credentials import StaticCredentialStore

Handler = Callable[[httpx.Request], httpx.Response | Awaitable[httpx.Response]]


def mock_transport(client: BaseLLMClient, transport: httpx.MockTransport | Handler) -> None:
    """Answer the client's requests here instead of over the network."""

    if not isinstance(transport, httpx.MockTransport):
        transport = httpx.MockTransport(transport)  # type: ignore[arg-type]
    client._http = httpx.AsyncClient(
        base_url=client._http.base_url,
        transport=transport,
    )


def hosted_client(
    provider: str,
    handler: httpx.MockTransport | Handler | None = None,
    *,
    credentials: CredentialStore | None = None,
    model: str | None = None,
    base_url: str | None = None,
    timeouts: LLMHTTPTimeouts | None = None,
    options: Mapping[str, Any] | None = None,
    spec_file: Path = SPEC_FILE,
) -> BaseLLMClient:
    """``options``: over the spec's. ``handler`` None: a real connection to ``base_url``."""

    entry = load_llm_spec(spec_file).entry(provider)
    client = cast(
        BaseLLMClient,
        build_client(
            AdapterContext(
                provider=provider,
                spec=entry.provider(),
                model=model or entry.default_model,
                base_url=base_url or entry.base_url,
                credentials=credentials or StaticCredentialStore({provider: "test-key"}),
                timeouts=timeouts or LLMHTTPTimeouts(),
                options=entry.options | dict(options or {}),
                model_structured_outputs=entry.model_structured_outputs(),
            )
        ),
    )
    if handler is not None:
        mock_transport(client, handler)
    return client
