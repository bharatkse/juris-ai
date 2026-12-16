"""
`make llm-models-sync`: fetch each provider's model list now and check its
new models (LLMModelSyncService.run_all), then exit. The same run the API
starts at startup and when a key is set; a provider another process is
running is skipped (advisory lock). There is no scheduler: run it daily
from cron or CI if the list should follow the providers between restarts.

Its LLM calls (the checks) are recorded with no user, as internal calls,
and count toward no one's quota. Exits 1 if any provider's list couldn't be
fetched.
"""

from __future__ import annotations

import asyncio
import sys

from adapters.persistence.llm_model_catalog import ModelCatalogCache
from adapters.persistence.sqlalchemy.session import engine, session_factory
from adapters.persistence.token_usage_recorder import TokenUsageRecorder
from application.services.llm_model_sync import RunOutcomeEnum
from config.settings import get_settings
from core.token_usage import install_token_usage_sink
from wiring.factories.cache import build_cache
from wiring.factories.llm_models import build_llm_model_objects
from wiring.factories.llm_resolver import (
    ResolverModelChecker,
    build_credential_store,
    build_llm_resolver,
)
from wiring.runtime_settings import RuntimeSettingsService


async def main() -> int:
    settings = get_settings()
    runtime = RuntimeSettingsService(
        settings=settings,
        session_factory=session_factory,
        ttl_seconds=settings.features.RUNTIME_SETTINGS_TTL_S,
    )
    await runtime.start()
    credentials = build_credential_store(settings=settings)
    resolver = build_llm_resolver(settings=settings, credentials=credentials)
    checker = ResolverModelChecker(
        resolver=resolver,
        settings=settings,
        local_base_url=lambda: runtime.current().local_base_url,
    )
    recorder = TokenUsageRecorder(
        session_factory=session_factory, timezone=settings.rate_limit.quota_timezone
    )
    install_token_usage_sink(recorder.record)
    recorder.start()
    objects = build_llm_model_objects(
        settings=settings,
        engine=engine,
        session_factory=session_factory,
        catalog=ModelCatalogCache(session_factory=session_factory),
        keys=credentials,
        cache=build_cache(settings=settings),
        lister=checker,
        checker=checker,
    )
    try:
        results = await objects.sync.run_all()
    finally:
        await resolver.aclose()
        install_token_usage_sink(None)
        await recorder.stop()
        await runtime.stop()
        await engine.dispose()
    for provider, result in results.items():
        detail = f" ({result.error.value})" if result.error is not None else ""
        print(
            f"{provider}: {result.outcome.value}{detail}, "
            f"{result.added} added, {result.retired} retired"
        )
    return 1 if any(r.outcome is RunOutcomeEnum.SYNC_FAILED for r in results.values()) else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
