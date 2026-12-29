"""
scripts/python/prune_token_usage.py: each table's cutoff, and a dry run
that counts without deleting.
"""

from __future__ import annotations

import importlib.util
import sys
import uuid
from datetime import UTC, date, datetime
from pathlib import Path
from types import ModuleType

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from adapters.persistence.sqlalchemy.repositories.llm_call_token_usage import (
    LLMCallTokenUsageRepository,
)
from core.token_usage import LLMCallTokenUsageDTO

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "python" / "prune_token_usage.py"


def _script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("prune_token_usage", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_each_table_has_its_own_cutoff() -> None:
    limits = _script().cutoffs(now=datetime(2026, 4, 1, 12, tzinfo=UTC), retention_days=90)

    assert limits.calls_before == datetime(2026, 1, 1, 12, tzinfo=UTC)
    assert limits.quota_windows_before == date(2026, 2, 4)
    assert limits.rate_minutes_before == datetime(2026, 3, 31, 12, tzinfo=UTC)


@pytest.mark.asyncio
async def test_a_dry_run_counts_and_deletes_nothing(engine: AsyncEngine) -> None:
    module = _script()
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    request_id = f"req-{uuid.uuid4().hex}"
    # Older than any row another test writes.
    old = datetime(1999, 6, 1, tzinfo=UTC)
    async with sessions() as session:
        await LLMCallTokenUsageRepository(session=session).add_many(
            [
                LLMCallTokenUsageDTO(
                    user_id=None,
                    conversation_id=None,
                    request_id=request_id,
                    role="internal",
                    provider="groq",
                    model="m",
                    status="ok",
                    latency_ms=1,
                    created_at=old,
                    total_tokens=1,
                )
            ]
        )
        await session.commit()
    limits = module.PruneCutoffs(
        calls_before=datetime(1999, 6, 2, tzinfo=UTC),
        quota_windows_before=date(1999, 6, 2),
        rate_minutes_before=datetime(1999, 6, 2, tzinfo=UTC),
    )

    dry = await module.prune(sessions, limits, delete=False)
    deleted = await module.prune(sessions, limits, delete=True)
    again = await module.prune(sessions, limits, delete=False)

    assert (dry.calls, deleted.calls, again.calls) == (1, 1, 0)
