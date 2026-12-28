"""
The global LLM models (llm_provider_models): every model a provider offers,
pulled from its model list, and what the role resolution reads of them.

A model can be picked for an LLM role (a user's pick, or the global
default) only while ready: its check passed (listed by the provider, and
one structured call worked). ``"latest"`` as a global default's model
means the provider's newest ready model. Types and pure helpers only.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

LOCAL_PROVIDER = "local"

# A global default's model meaning "the provider's newest ready model". Not
# for local: Ollama's dates are pull times, not release dates.
LATEST_MODEL = "latest"


class ModelStatusEnum(StrEnum):
    NEEDS_CHECK = "needs_check"  # new (or back in the provider's list): not checked yet
    READY = "ready"
    FAILED = "failed"  # the last check failed: status_detail says why
    RETIRED = "retired"  # the provider no longer lists it (row kept)


class ModelCheckErrorEnum(StrEnum):
    """Why a model check or a model-list sync failed. A code only: never the provider's text."""

    MODEL_NOT_FOUND = "model_not_found"
    STRUCTURED_OUTPUT_UNSUPPORTED = "structured_output_unsupported"
    AUTH_FAILED = "auth_failed"
    RATE_LIMITED = "rate_limited"
    TIMEOUT = "timeout"
    PROVIDER_ERROR = "provider_error"


class KeyStatusEnum(StrEnum):
    """A provider's shared key, as everyone sees it."""

    NONE = "none"  # no stored key and no env var
    READY = "ready"  # a stored key that opens, or the env var
    INVALID = "invalid"  # a stored key that can't be opened (the app secret changed)


class ModelNotListedError(Exception):
    """The provider doesn't list the model (a check's model_not_found)."""


@dataclass(frozen=True, slots=True)
class ListedModel:
    """One entry of a provider's model list."""

    model: str
    # The provider's "created"; None for local.
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class CatalogModel:
    """A global model as the role resolution sees it."""

    id: str
    provider: str
    model: str
    status: ModelStatusEnum
    provider_created_at: datetime | None = None


def newest_first(model: CatalogModel) -> tuple[bool, datetime | None, str]:
    """
    Sort key, with ``reverse=True``: dated before undated, newer first, then
    the model id descending.
    """

    return (model.provider_created_at is not None, model.provider_created_at, model.model)


@dataclass(frozen=True)
class ModelCatalog:
    """Every global model, indexed for the role resolution (one snapshot per read)."""

    models: tuple[CatalogModel, ...] = ()
    _by_id: dict[str, CatalogModel] = field(init=False, repr=False)
    _by_name: dict[tuple[str, str], CatalogModel] = field(init=False, repr=False)
    _latest: dict[str, CatalogModel] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_by_id", {model.id: model for model in self.models})
        object.__setattr__(
            self, "_by_name", {(model.provider, model.model): model for model in self.models}
        )
        latest: dict[str, CatalogModel] = {}
        # Local has no "latest": its dates are pull times.
        ready = (
            model
            for model in self.models
            if model.status is ModelStatusEnum.READY and model.provider != LOCAL_PROVIDER
        )
        for model in sorted(ready, key=newest_first, reverse=True):
            latest.setdefault(model.provider, model)
        object.__setattr__(self, "_latest", latest)

    @classmethod
    def of(cls, models: Iterable[CatalogModel]) -> ModelCatalog:
        return cls(models=tuple(models))

    def get(self, model_id: str) -> CatalogModel | None:
        return self._by_id.get(model_id)

    def find(self, provider: str, model: str) -> CatalogModel | None:
        return self._by_name.get((provider, model))

    def latest(
        self, provider: str, *, without: frozenset[tuple[str, str]] = frozenset()
    ) -> CatalogModel | None:
        """
        The provider's newest ready model (newest provider_created_at; tie:
        id descending). None for local, and for a provider with no ready model.
        ``without``: (provider, model) pairs to pass over.
        """

        newest = self._latest.get(provider)
        if newest is None or (provider, newest.model) not in without:
            return newest
        others = [
            model
            for model in self.ready()
            if model.provider == provider and (provider, model.model) not in without
        ]
        return max(others, key=newest_first, default=None)

    def is_latest(self, model: CatalogModel) -> bool:
        latest = self._latest.get(model.provider)
        return latest is not None and latest.id == model.id

    def ready(self) -> tuple[CatalogModel, ...]:
        return tuple(model for model in self.models if model.status is ModelStatusEnum.READY)


def excluded(model: str, patterns: Iterable[str]) -> bool:
    """A non-chat model (image, audio, embedding, guard...): its id contains a pattern."""

    name = model.lower()
    return any(pattern.lower() in name for pattern in patterns)


KeyStatuses = Mapping[str, KeyStatusEnum]
