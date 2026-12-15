"""
scripts/python/rotate_llm_credentials.py on the unit-test SQLite database:
rows sealed under an old master key version are resealed under the current
one (same key, fingerprint, updated_at and associated data; version up;
audited as "rotate"), a dry run writes nothing, a second run finds nothing,
a row that won't open is left alone, and a row changed meanwhile is
skipped as a conflict.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from types import ModuleType

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from adapters.persistence.sqlalchemy.models.llm_provider_setting import (
    LLMProviderSetting,
    LLMProviderSettingsAuditLog,
)
from adapters.persistence.sqlalchemy.repositories.llm_provider_setting import credential_scope
from adapters.security.credential_crypto import (
    CredentialCipherError,
    SealedCredential,
    StorageCipher,
)

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "python" / "rotate_llm_credentials.py"
MASTER_V1 = os.urandom(32)
MASTER_V2 = os.urandom(32)
MASTER_V3 = os.urandom(32)
OLD = StorageCipher(keys={1: MASTER_V1}, current_version=1)
ROTATING = StorageCipher(keys={1: MASTER_V1, 2: MASTER_V2}, current_version=2)
NEW_ONLY = StorageCipher(keys={2: MASTER_V2}, current_version=2)


def _script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("rotate_llm_credentials", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class _Rows:
    """Users' rows this test wrote, and their audit rows; deletes only those."""

    def __init__(self, factory: async_sessionmaker[AsyncSession]) -> None:
        self._factory = factory
        self.owners: set[str] = set()

    async def put(self, key: str, *, cipher: StorageCipher, provider: str = "xai") -> str:
        owner = f"user-rotate-{uuid.uuid4().hex}"
        sealed = cipher.encrypt(credential_scope(owner, provider), key.encode())
        async with self._factory() as session:
            row = LLMProviderSetting(
                owner_user_id=owner,
                provider=provider,
                encrypted_api_key=sealed.ciphertext,
                api_key_nonce=sealed.nonce,
                api_key_version=sealed.key_version,
                api_key_fingerprint=key[-4:],
                version=3,
            )
            session.add(row)
            await session.commit()
        self.owners.add(owner)
        return owner

    async def get(self, owner: str) -> LLMProviderSetting:
        async with self._factory() as session:
            return (
                await session.execute(
                    select(LLMProviderSetting).where(LLMProviderSetting.owner_user_id == owner)
                )
            ).scalar_one()

    async def audit(self, owner: str) -> list[LLMProviderSettingsAuditLog]:
        async with self._factory() as session:
            result = await session.execute(
                select(LLMProviderSettingsAuditLog).where(
                    LLMProviderSettingsAuditLog.owner_user_id == owner
                )
            )
            return list(result.scalars())

    async def cleanup(self) -> None:
        if not self.owners:
            return
        async with self._factory() as session:
            await session.execute(
                delete(LLMProviderSettingsAuditLog).where(
                    LLMProviderSettingsAuditLog.owner_user_id.in_(self.owners)
                )
            )
            await session.execute(
                delete(LLMProviderSetting).where(LLMProviderSetting.owner_user_id.in_(self.owners))
            )
            await session.commit()


@pytest_asyncio.fixture
async def factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


@pytest_asyncio.fixture
async def rows(factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[_Rows]:
    writer = _Rows(factory)
    yield writer
    await writer.cleanup()


def _open(cipher: StorageCipher, row: LLMProviderSetting) -> str:
    return cipher.decrypt(
        credential_scope(row.owner_user_id, row.provider),
        SealedCredential(
            ciphertext=row.encrypted_api_key,
            nonce=row.api_key_nonce,
            key_version=row.api_key_version,
        ),
    ).decode()


@pytest.mark.asyncio
async def test_old_rows_are_resealed_under_the_current_version(factory, rows) -> None:
    owner = await rows.put("xai-alice-key-AAAA1111", cipher=OLD)
    before = await rows.get(owner)

    counts = await _script().rotate(factory, ROTATING, write=True)

    assert (counts.resealed, counts.unreadable, counts.conflicts) == (1, 0, 0)
    after = await rows.get(owner)
    assert after.api_key_version == 2
    assert after.version == before.version + 1
    assert after.api_key_fingerprint == "1111"
    assert after.updated_at == before.updated_at
    assert after.api_key_nonce != before.api_key_nonce
    # Opens with the new key alone, still bound to its own scope.
    assert _open(NEW_ONLY, after) == "xai-alice-key-AAAA1111"
    after.owner_user_id = f"user-other-{uuid.uuid4().hex}"
    with pytest.raises(CredentialCipherError):
        _open(NEW_ONLY, after)
    [audit] = await rows.audit(owner)
    assert (audit.action, audit.actor_user_id, audit.api_key_fingerprint) == (
        "rotate",
        None,
        "1111",
    )


@pytest.mark.asyncio
async def test_a_dry_run_counts_and_writes_nothing(factory, rows) -> None:
    owner = await rows.put("xai-bob-key-BBBB2222", cipher=OLD)
    before = await rows.get(owner)

    counts = await _script().rotate(factory, ROTATING, write=False)

    assert counts.resealed == 1
    after = await rows.get(owner)
    assert (after.api_key_version, after.version) == (1, before.version)
    assert after.encrypted_api_key == before.encrypted_api_key
    assert await rows.audit(owner) == []


@pytest.mark.asyncio
async def test_a_second_run_finds_nothing_to_reseal(factory, rows) -> None:
    await rows.put("xai-carol-key-CCCC3333", cipher=OLD)
    await rows.put("xai-dave-key-DDDD4444", cipher=ROTATING)
    module = _script()

    first = await module.rotate(factory, ROTATING, write=True)
    second = await module.rotate(factory, ROTATING, write=True)

    assert (first.current, first.resealed) == (1, 1)
    assert (second.current, second.resealed) == (2, 0)
    assert second.complete


@pytest.mark.asyncio
async def test_a_row_that_wont_open_is_left_alone(factory, rows) -> None:
    owner = await rows.put(
        "xai-erin-key-EEEE5555", cipher=StorageCipher(keys={3: MASTER_V3}, current_version=3)
    )
    before = await rows.get(owner)

    counts = await _script().rotate(factory, ROTATING, write=True)

    assert (counts.unreadable, counts.resealed) == (1, 0)
    assert not counts.complete
    after = await rows.get(owner)
    assert (after.api_key_version, after.version) == (3, before.version)
    assert after.encrypted_api_key == before.encrypted_api_key


@pytest.mark.asyncio
async def test_a_row_changed_meanwhile_is_a_conflict(factory, rows) -> None:
    owner = await rows.put("xai-frank-key-FFFF6666", cipher=OLD)
    opened = 0

    def racing() -> AsyncSession:
        # The second session is the reseal's: a write lands just before it.
        nonlocal opened
        opened += 1
        return _Racing(factory, owner) if opened == 2 else factory()

    counts = await _script().rotate(racing, ROTATING, write=True)

    assert (counts.conflicts, counts.resealed) == (1, 0)
    assert not counts.complete
    after = await rows.get(owner)
    assert after.api_key_version == 1
    assert await rows.audit(owner) == []


class _Racing:
    """A session context that bumps the row's version before handing over."""

    def __init__(self, factory: async_sessionmaker[AsyncSession], owner: str) -> None:
        self._factory = factory
        self._owner = owner
        self._session: AsyncSession | None = None

    async def __aenter__(self) -> AsyncSession:
        async with self._factory() as other:
            await other.execute(
                update(LLMProviderSetting)
                .where(LLMProviderSetting.owner_user_id == self._owner)
                .values(version=LLMProviderSetting.version + 1)
            )
            await other.commit()
        self._session = self._factory()
        return await self._session.__aenter__()

    async def __aexit__(self, *exc: object) -> None:
        assert self._session is not None
        await self._session.__aexit__(*exc)


def test_the_report_carries_counts_only() -> None:
    module = _script()
    counts = module.RotationCounts(current=4, resealed=2, unreadable=1, conflicts=0)

    text = module.report(counts, write=True, version=2)

    assert "resealed" in text and "won't open" in text
    assert "PREVIOUS_*" not in text  # not complete: the old key is still needed
    complete = module.report(
        module.RotationCounts(current=6, resealed=0, unreadable=0, conflicts=0),
        write=True,
        version=2,
    )
    assert "PREVIOUS_* master key can be removed" in complete
