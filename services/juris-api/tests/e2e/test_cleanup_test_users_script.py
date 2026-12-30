"""
scripts/bash/cleanup-test-users.sh deletes the saved agent state of the users it
deletes, and nobody else's. It runs psql inside the local Postgres container, so
this is skipped where there is none (CI).
"""

from __future__ import annotations

import subprocess
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio

from adapters.persistence.sqlalchemy.models.user import User
from adapters.persistence.sqlalchemy.session import dispose_engine, engine, session_factory
from tests.e2e.deletion_helpers import Scope, runs_of, scoped, state_rows
from tests.e2e.test_agent_state_cleanup import EMPTY, FULL, Rows

SCRIPT = Path(__file__).parents[2] / "scripts/bash/cleanup-test-users.sh"


def _container_runs() -> bool:
    try:
        return (
            subprocess.run(
                ["docker", "exec", "juris_ai_postgres", "true"], capture_output=True, timeout=10
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


pytestmark = pytest.mark.skipif(
    not _container_runs(), reason="needs the juris_ai_postgres container"
)


@pytest_asyncio.fixture
async def scope() -> AsyncIterator[Scope]:
    await dispose_engine()
    async with scoped() as scope:
        yield scope


def _script(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT), "--database", str(engine.url.database), *arguments],
        capture_output=True,
        text=True,
        timeout=60,
    )


@pytest.mark.asyncio
async def test_the_state_goes_with_its_users(scope: Scope) -> None:
    rows = Rows(scope)
    gone, stays = await rows.user(), await rows.user()
    async with session_factory() as session:
        user = await session.get(User, gone)
        assert user is not None
        email = user.email
    theirs = await rows.conversation(gone, deleted=False)
    others = await rows.conversation(stays, deleted=False)

    recorded = await rows.run(theirs, gone)
    older, shared = uuid.uuid4(), uuid.uuid4()
    await rows.message(theirs, older)
    await rows.state(f"{older}")
    await rows.state(f"{older}:guardrail-retry-1")
    for conversation in (theirs, others):
        await rows.message(conversation, shared)
    await rows.state(str(shared))
    kept = await rows.run(others, stays)

    counts = (
        "users=1,conversations=1,messages=2,agent_runs=1,"
        "checkpoints=3,checkpoint_blobs=3,checkpoint_writes=3"
    )
    dry = _script("--pattern", email)
    assert dry.returncode == 0, dry.stderr
    assert "DRY RUN" in dry.stdout
    assert await state_rows(recorded) == FULL

    wrong = _script("--pattern", email, "--apply", "--expect", counts.replace("s=3", "s=2", 1))
    assert "counts differ" in wrong.stderr
    assert await state_rows(recorded) == FULL

    done = _script("--pattern", email, "--apply", "--expect", counts)
    assert done.returncode == 0, done.stderr
    assert await state_rows(recorded, str(older), f"{older}:guardrail-retry-1") == EMPTY
    assert await runs_of(theirs) == []
    # Another user's, and one that may be another user's, stay.
    assert await state_rows(kept) == FULL
    assert await state_rows(str(shared)) == FULL
