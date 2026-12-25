"""
The global model list's process-lifetime objects (main.py's lifespan, and
the `make llm-models-sync` CLI):

- the ModelCatalogCache passed in (main.py builds it before
  RuntimeSettingsService.start() to register its llm_models_changed NOTIFY
  callback) is dropped after this process's own writes too;
- UserRoleResolver: user pick, then the global default (a model or
  "latest"), then the local default; shared by the turn config and the
  settings APIs;
- UserRolePicks: users' raw role picks, cached in Redis (fail-open) only
  when CACHE_BACKEND=redis; with the in-process cache every read goes to
  the database (a per-worker cache couldn't be written through to the
  other workers);
- LLMModelSyncService: one runner per provider across every worker (a
  Postgres advisory lock on the app engine).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from adapters.cache.base import AbstractCache
from adapters.cache.fail_open import FailOpenCache
from adapters.cache.redis_cache import RedisCache
from adapters.persistence.llm_model_catalog import ModelCatalogCache
from adapters.persistence.sqlalchemy.advisory_lock import AdvisoryLock
from application.services.llm_model_sync import (
    LLMModelSyncService,
    ModelChecker,
    ModelLister,
)
from application.services.user_llm_settings import (
    KeyStatusPort,
    UserRolePicks,
    UserRoleResolver,
)
from config.settings import Settings

# The advisory lock names: "llm_models:<provider>".
SYNC_LOCK_PREFIX = "llm_models"


@dataclass(frozen=True, slots=True)
class LLMModelObjects:
    catalog: ModelCatalogCache
    resolver: UserRoleResolver
    picks: UserRolePicks
    sync: LLMModelSyncService


def picks_cache(cache: AbstractCache) -> RedisCache | None:
    """
    The Redis cache under the fail-open wrapper: the pick cache tells a
    Redis error from a miss itself (it deletes the key on a failed write),
    and still reads the database on either.
    """

    inner = cache.wrapped if isinstance(cache, FailOpenCache) else cache
    return inner if isinstance(inner, RedisCache) else None


def build_llm_model_objects(
    *,
    settings: Settings,
    engine: AsyncEngine,
    session_factory: Callable[[], AsyncSession],
    catalog: ModelCatalogCache,
    keys: KeyStatusPort,
    cache: AbstractCache,
    lister: ModelLister,
    checker: ModelChecker,
) -> LLMModelObjects:
    providers = settings.llm.LLM_PROVIDERS
    return LLMModelObjects(
        catalog=catalog,
        resolver=UserRoleResolver(
            keys=keys,
            catalog=catalog,
            providers=providers,
            model_capabilities=settings.llm.LLM_MODEL_CATALOG,
            cost_gated_enabled=settings.llm.LLM_COST_GATED_MODELS_ENABLED,
        ),
        picks=UserRolePicks(cache=picks_cache(cache)),
        sync=LLMModelSyncService(
            session_factory=session_factory,
            lister=lister,
            checker=checker,
            lock=AdvisoryLock(engine=engine, prefix=SYNC_LOCK_PREFIX),
            providers=providers,
            exclude_patterns=settings.llm.LLM_MODEL_EXCLUDE_PATTERNS,
            on_changed=catalog.invalidate,
        ),
    )
