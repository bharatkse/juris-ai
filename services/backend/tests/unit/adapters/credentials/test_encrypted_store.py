"""
EncryptedCredentialStore on the unit-test SQLite database: one shared key
per provider (stored, then env), a fresh decrypt on every call (no plaintext
cache), invalidation on a write's notification, and a stored key that can't
be opened (the app secret changed, or moved to another provider): key_invalid,
one warning, never a startup failure.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from unittest.mock import patch

import pytest
import pytest_asyncio
from pydantic import SecretStr
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from adapters.credentials.encrypted_store import EncryptedCredentialStore
from adapters.persistence.sqlalchemy.models.llm_provider_setting import LLMProviderSetting
from adapters.security.credential_crypto import StorageCipher
from core.enums import LLMProviderEnum
from core.exceptions.credentials import CredentialDecryptError, LLMCredentialMissingError
from core.llm_models import KeyStatusEnum

SECRET = SecretStr("unit-test-app-secret-0123456789")
OTHER_SECRET = SecretStr("another-app-secret-0123456789")
DB_KEY = "xai-stored-key-AAAA1111"
ENV_KEY = "xai-env-key-BBBB2222"
XAI = LLMProviderEnum.XAI


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class _Rows:
    """Writes sealed rows and deletes only the providers it wrote."""

    def __init__(self, factory: async_sessionmaker[AsyncSession]) -> None:
        self._factory = factory
        self.created: set[str] = set()

    async def put(
        self,
        provider: LLMProviderEnum,
        key: str,
        *,
        secret: SecretStr = SECRET,
        sealed_for: str | None = None,
        version: int = 1,
    ) -> None:
        sealed = StorageCipher(app_secret=secret).encrypt(
            sealed_for or provider.value, key.encode()
        )
        async with self._factory() as session:
            row = (
                await session.execute(
                    select(LLMProviderSetting).where(LLMProviderSetting.provider == provider.value)
                )
            ).scalar_one_or_none() or LLMProviderSetting(provider=provider.value)
            row.encrypted_api_key = sealed.ciphertext
            row.api_key_nonce = sealed.nonce
            row.api_key_fingerprint = key[-4:]
            row.version = version
            session.add(row)
            await session.commit()
        self.created.add(provider.value)

    async def cleanup(self) -> None:
        if not self.created:
            return
        async with self._factory() as session:
            await session.execute(
                delete(LLMProviderSetting).where(LLMProviderSetting.provider.in_(self.created))
            )
            await session.commit()
        self.created.clear()


@pytest_asyncio.fixture
async def factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


@pytest_asyncio.fixture
async def rows(factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[_Rows]:
    writer = _Rows(factory)
    yield writer
    await writer.cleanup()


def _store(
    factory: async_sessionmaker[AsyncSession],
    *,
    env: str | None = None,
    clock: _Clock | None = None,
    secret: SecretStr = SECRET,
) -> EncryptedCredentialStore:
    return EncryptedCredentialStore(
        session_factory=factory,
        cipher=StorageCipher(app_secret=secret),
        env_keys={XAI: SecretStr(env) if env is not None else None},
        ttl_seconds=30,
        clock=clock or _Clock(),
    )


async def _key(store: EncryptedCredentialStore) -> tuple[str, str]:
    resolved = await store.get_api_key(XAI)
    return resolved.key.get_secret_value(), resolved.source.value


async def test_a_stored_key_wins_over_env(factory, rows) -> None:
    await rows.put(XAI, DB_KEY)

    assert await _key(_store(factory, env=ENV_KEY)) == (DB_KEY, "global")


async def test_env_is_the_fallback_without_a_stored_key(factory) -> None:
    assert await _key(_store(factory, env=ENV_KEY)) == (ENV_KEY, "env")


async def test_no_key_anywhere_is_a_missing_credential(factory) -> None:
    store = _store(factory)

    with pytest.raises(LLMCredentialMissingError):
        await store.get_api_key(XAI)
    assert (await store.key_status(XAI)).key_status is KeyStatusEnum.NONE


async def test_an_empty_env_value_is_no_key(factory) -> None:
    with pytest.raises(LLMCredentialMissingError):
        await _store(factory, env="").get_api_key(XAI)


async def test_key_status_reports_stored_env_and_none_without_the_key(factory, rows) -> None:
    store = _store(factory, env=ENV_KEY)
    from_env = await store.key_status(XAI)
    assert (from_env.key_status, from_env.from_env, from_env.fingerprint) == (
        KeyStatusEnum.READY,
        True,
        None,
    )

    await rows.put(XAI, DB_KEY)
    store.invalidate("xai")
    stored = await store.key_status(XAI)

    assert (stored.key_status, stored.from_env, stored.fingerprint) == (
        KeyStatusEnum.READY,
        False,
        "1111",
    )
    assert DB_KEY not in repr(stored)


async def test_every_call_decrypts_again(factory, rows) -> None:
    await rows.put(XAI, DB_KEY)
    store = _store(factory)

    with patch.object(
        StorageCipher, "decrypt", autospec=True, side_effect=StorageCipher.decrypt
    ) as spy:
        await _key(store)
        await _key(store)

    assert spy.call_count == 2


async def test_the_store_keeps_no_plaintext(factory, rows) -> None:
    await rows.put(XAI, DB_KEY)
    store = _store(factory)

    await _key(store)
    await store.key_status(XAI)

    held = repr(vars(store)) + repr(store._rows) + repr(store._opens)
    assert DB_KEY not in held
    assert DB_KEY not in repr(store)


async def test_a_changed_key_is_used_once_notified(factory, rows) -> None:
    await rows.put(XAI, DB_KEY)
    store = _store(factory)
    assert await _key(store) == (DB_KEY, "global")

    await rows.put(XAI, "xai-new-key-CCCC3333", version=2)
    assert await _key(store) == (DB_KEY, "global")

    store.invalidate("xai")
    assert await _key(store) == ("xai-new-key-CCCC3333", "global")


async def test_cached_rows_expire_after_the_ttl(factory, rows) -> None:
    clock = _Clock()
    store = _store(factory, env=ENV_KEY, clock=clock)
    assert await _key(store) == (ENV_KEY, "env")

    await rows.put(XAI, DB_KEY)
    clock.now += 31

    assert await _key(store) == (DB_KEY, "global")


async def test_an_unreadable_table_keeps_the_last_rows(factory, rows, caplog) -> None:
    clock = _Clock()
    await rows.put(XAI, DB_KEY)
    store = _store(factory, clock=clock)
    await _key(store)

    def broken() -> AsyncSession:
        raise ConnectionError("db down")

    store._session_factory = broken
    clock.now += 31

    with caplog.at_level(logging.WARNING):
        assert await _key(store) == (DB_KEY, "global")

    assert "could not be read" in caplog.text


# -- a stored key that can't be opened: key_invalid, never a startup failure ----------


async def test_a_changed_app_secret_makes_the_key_invalid_with_one_warning(
    factory, rows, caplog
) -> None:
    await rows.put(XAI, DB_KEY, secret=OTHER_SECRET)
    store = _store(factory, env=ENV_KEY)

    with caplog.at_level(logging.WARNING):
        await store.check_startup(expected_providers=[XAI])
        status = await store.key_status(XAI)
        with pytest.raises(CredentialDecryptError):
            await store.get_api_key(XAI)
        with pytest.raises(CredentialDecryptError):
            await store.get_api_key(XAI)

    assert status.key_status is KeyStatusEnum.INVALID
    assert status.fingerprint == "1111"
    warnings = [r for r in caplog.records if "can't be opened" in r.getMessage()]
    assert len(warnings) == 1
    assert DB_KEY not in caplog.text


async def test_a_row_sealed_for_another_provider_is_invalid(factory, rows) -> None:
    # A groq ciphertext copied onto the xai row: the associated data doesn't match.
    await rows.put(XAI, DB_KEY, sealed_for="groq")
    store = _store(factory)

    assert (await store.key_status(XAI)).key_status is KeyStatusEnum.INVALID
    with pytest.raises(CredentialDecryptError):
        await store.get_api_key(XAI)


async def test_re_entering_the_key_makes_it_ready_again(factory, rows) -> None:
    await rows.put(XAI, DB_KEY, secret=OTHER_SECRET)
    store = _store(factory)
    assert (await store.key_status(XAI)).key_status is KeyStatusEnum.INVALID

    await rows.put(XAI, "xai-new-key-CCCC3333", version=2)
    store.invalidate("xai")

    assert (await store.key_status(XAI)).key_status is KeyStatusEnum.READY
    assert await _key(store) == ("xai-new-key-CCCC3333", "global")


async def test_startup_warns_for_a_provider_in_use_with_no_key(factory, caplog) -> None:
    with caplog.at_level(logging.WARNING):
        await _store(factory).check_startup(expected_providers=[XAI])

    assert "has no API key" in caplog.text
