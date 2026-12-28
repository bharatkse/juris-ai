"""
LLM adapters by name: which client class talks to a provider's API.

An adapter is one module in this package whose client class is decorated
with ``@register_adapter("<name>")``; a provider names it in
llm_providers.yaml. Every module here is imported on first use, so a new
adapter file needs no edit anywhere else.

The class provides ``options_model`` (the pydantic model its spec
``options`` must fit) and ``from_context()``.
"""

from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, ClassVar, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from adapters.clients.llm.base import LLMClient
from adapters.clients.llm.http_timeouts import LLMHTTPTimeouts
from config.llm_providers import ProviderSpec, StructuredOutputMode
from core.credentials import CredentialStore
from core.exceptions.client import ClientConfigurationError
from core.runtime_config import RuntimeConfig, current_runtime_config


@dataclass(frozen=True, slots=True)
class AdapterContext:
    """Everything an adapter builds a client from. Holds no key."""

    provider: str
    spec: ProviderSpec
    model: str
    base_url: str
    credentials: CredentialStore
    timeouts: LLMHTTPTimeouts = field(default_factory=LLMHTTPTimeouts)
    options: Mapping[str, Any] = field(default_factory=dict)
    # Model id -> its structured_output, where it isn't the provider's. By id,
    # not for ``model`` alone: a request can name another model.
    model_structured_outputs: Mapping[str, StructuredOutputMode] = field(default_factory=dict)
    # The turn's settings, for an adapter that reads them on every call.
    runtime: Callable[[], RuntimeConfig] = current_runtime_config


class Adapter(Protocol):
    options_model: ClassVar[type[BaseModel]]

    @classmethod
    def from_context(cls, context: AdapterContext) -> LLMClient: ...


_adapters: dict[str, type[Adapter]] = {}
A = TypeVar("A", bound=type[Adapter])


def register_adapter(name: str) -> Callable[[A], A]:
    def register(cls: A) -> A:
        known = _adapters.get(name)
        if known is not None and known.__qualname__ != cls.__qualname__:
            raise ClientConfigurationError(message=f"LLM adapter {name!r} is registered twice.")
        _adapters[name] = cls
        return cls

    return register


@lru_cache(maxsize=1)
def _load_modules() -> None:
    package = __name__.rpartition(".")[0]
    for module in pkgutil.iter_modules(importlib.import_module(package).__path__):
        importlib.import_module(f"{package}.{module.name}")


def adapters() -> Mapping[str, type[Adapter]]:
    _load_modules()
    return _adapters


def build_client(context: AdapterContext) -> LLMClient:
    """The client for one (provider, model)."""

    return _checked(
        context.provider, context.spec, context.options, context.model_structured_outputs
    ).from_context(context)


def _checked(
    provider: str,
    spec: ProviderSpec,
    options: Mapping[str, Any],
    model_outputs: Mapping[str, StructuredOutputMode],
) -> type[Adapter]:
    adapter = adapters().get(spec.adapter)
    if adapter is None:
        raise ClientConfigurationError(
            message=f"LLM provider {provider!r}: unknown adapter {spec.adapter!r} "
            f"(known: {', '.join(sorted(adapters()))})."
        )
    try:
        # The modes as context: an option may not fit one of them.
        adapter.options_model.model_validate(
            dict(options),
            context={"structured_outputs": {spec.structured_output, *model_outputs.values()}},
        )
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(map(str, error['loc']))}: {error['msg']}"
            for error in exc.errors(include_input=False, include_url=False)
        )
        raise ClientConfigurationError(
            message=f"LLM provider {provider!r}: options for adapter {spec.adapter!r}: {problems}"
        ) from None
    return adapter


def check_adapters(
    providers: Mapping[str, ProviderSpec],
    options_for: Callable[[str], Mapping[str, Any]],
    model_outputs_for: Callable[[str], Mapping[str, StructuredOutputMode]],
) -> None:
    """At startup: every provider's adapter exists and takes its options."""

    for name, spec in providers.items():
        _checked(name, spec, options_for(name), model_outputs_for(name))
