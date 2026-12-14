"""
EncryptedCredentialStore on the unit-test SQLite database: database over
env precedence, a fresh decrypt on every call (no plaintext cache),
invalidation, decrypt failures, and the startup checks.
"""

from __future__ import annotations

import logging
import os
from collections.abc import AsyncIterator
from unittest.mock import patch

import pytest
import pytest_asyncio
from pydantic import SecretStr
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from adapters.credentials.encrypted_store import EncryptedCredentialStore
from adapters.persistence.sqlalchemy.models.llm_credential import LLMProviderCredential
from adapters.security.credential_crypto import StorageCipher
from core.credentials import CredentialSourceEnum
from core.enums import LLMProviderEnum
from core.exceptions.credentials import (
    CredentialDecryptError,
    CredentialStorageConfigError,
    LLMCredentialMissingError,
)

MASTER_V1 = os.urandom(32)
MASTER_V2 = os.urandom(32)
DB_KEY = "xai-stored-key-AAAA1111"
ENV_KEY = "xai-env-key-BBBB2222"


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class _Rows:
    """Writes sealed rows and deletes only the ones it wrote."""

    def __init__(self, factory: async_sessionmaker[AsyncSession]) -> None:
        self._factory = factory
        self.created: set[str] = set()

    async def put(
        self,
        provider: LLMProviderEnum,
        key: str,
        *,
        cipher: StorageCipher,
        sealed_for: str | None = None,
        version: int = 1,
    ) -> None:
        sealed = cipher.encrypt(sealed_for or provider.value, key.encode())
        async with self._factory() as session:
            await session.merge(
                LLMProviderCredential(
                    provider=provider.value,
                    ciphertext=sealed.ciphertext,
                    nonce=sealed.nonce,
                    key_version=sealed.key_version,
                    fingerprint=key[-4:],
                    version=version,
                )
            )
            await session.commit()
        self.created.add(provider.value)

    async def cleanup(self) -> None:
        if not self.created:
            return
        async with self._factory() as session:
            await session.execute(
                delete(LLMProviderCredential).where(
                    LLMProviderCredential.provider.in_(self.created)
                )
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


def _cipher(current: int = 1, *, keys: dict[int, bytes] | None = None) -> StorageCipher:
    return StorageCipher(keys=keys or {1: MASTER_V1}, current_version=current)


def _store(
    factory: async_sessionmaker[AsyncSession],
    *,
    cipher: StorageCipher | None = None,
    env: str | None = None,
    clock: _Clock | None = None,
) -> EncryptedCredentialStore:
    return EncryptedCredentialStore(
        session_factory=factory,
        cipher=cipher,
        env_keys={LLMProviderEnum.XAI: SecretStr(env) if env is not None else None},
        ttl_seconds=30,
        clock=clock or _Clock(),
    )


# -- precedence ----------------------------------------------------------------


async def test_a_stored_key_wins_over_env(factory, rows) -> None:
    cipher = _cipher()
    await rows.put(LLMProviderEnum.XAI, DB_KEY, cipher=cipher)
    store = _store(factory, cipher=cipher, env=ENV_KEY)

    key = await store.get_api_key(LLMProviderEnum.XAI)
    status = await store.status(LLMProviderEnum.XAI)

    assert key.get_secret_value() == DB_KEY
    assert status.source is CredentialSourceEnum.DB
    assert status.fingerprint == "1111"
    assert status.version == 1


async def test_env_is_the_fallback_without_a_stored_key(factory) -> None:
    store = _store(factory, cipher=_cipher(), env=ENV_KEY)

    assert (await store.get_api_key(LLMProviderEnum.XAI)).get_secret_value() == ENV_KEY
    assert (await store.status(LLMProviderEnum.XAI)).source is CredentialSourceEnum.ENV


async def test_no_key_anywhere_is_a_missing_credential(factory) -> None:
    store = _store(factory, cipher=_cipher())

    with pytest.raises(LLMCredentialMissingError) as caught:
        await store.get_api_key(LLMProviderEnum.XAI)

    assert caught.value.error_code == "LLM_CREDENTIAL_MISSING"
    assert caught.value.status_code == 503
    assert (await store.status(LLMProviderEnum.XAI)).configured is False


async def test_an_empty_env_value_is_no_key(factory) -> None:
    store = _store(factory, cipher=_cipher(), env="")

    assert (await store.status(LLMProviderEnum.XAI)).source is CredentialSourceEnum.NONE


# -- no plaintext cache --------------------------------------------------------


async def test_every_call_decrypts_again(factory, rows) -> None:
    cipher = _cipher()
    await rows.put(LLMProviderEnum.XAI, DB_KEY, cipher=cipher)
    store = _store(factory, cipher=cipher)

    with patch.object(
        StorageCipher, "decrypt", autospec=True, side_effect=StorageCipher.decrypt
    ) as spy:
        await store.get_api_key(LLMProviderEnum.XAI)
        await store.get_api_key(LLMProviderEnum.XAI)

    assert spy.call_count == 2


async def test_the_store_keeps_no_plaintext(factory, rows) -> None:
    cipher = _cipher()
    await rows.put(LLMProviderEnum.XAI, DB_KEY, cipher=cipher)
    store = _store(factory, cipher=cipher)

    await store.get_api_key(LLMProviderEnum.XAI)

    held = repr(vars(store)) + repr(store._rows)
    assert DB_KEY not in held
    assert DB_KEY not in repr(store)


async def test_a_changed_key_is_used_on_the_next_call_once_notified(factory, rows) -> None:
    cipher = _cipher()
    await rows.put(LLMProviderEnum.XAI, DB_KEY, cipher=cipher)
    store = _store(factory, cipher=cipher)
    assert (await store.get_api_key(LLMProviderEnum.XAI)).get_secret_value() == DB_KEY

    await rows.put(LLMProviderEnum.XAI, "xai-new-key-CCCC3333", cipher=cipher, version=2)
    # Cached sealed rows until the write is notified...
    assert (await store.get_api_key(LLMProviderEnum.XAI)).get_secret_value() == DB_KEY
    store.invalidate("xai")

    assert (await store.get_api_key(LLMProviderEnum.XAI)).get_secret_value() == (
        "xai-new-key-CCCC3333"
    )


async def test_cached_rows_expire_after_the_ttl(factory, rows) -> None:
    cipher, clock = _cipher(), _Clock()
    store = _store(factory, cipher=cipher, env=ENV_KEY, clock=clock)
    assert (await store.get_api_key(LLMProviderEnum.XAI)).get_secret_value() == ENV_KEY

    await rows.put(LLMProviderEnum.XAI, DB_KEY, cipher=cipher)
    clock.now += 31

    assert (await store.get_api_key(LLMProviderEnum.XAI)).get_secret_value() == DB_KEY


async def test_an_unreadable_table_keeps_the_last_rows(factory, rows, caplog) -> None:
    cipher, clock = _cipher(), _Clock()
    await rows.put(LLMProviderEnum.XAI, DB_KEY, cipher=cipher)
    store = _store(factory, cipher=cipher, clock=clock)
    await store.get_api_key(LLMProviderEnum.XAI)

    def broken() -> AsyncSession:
        raise ConnectionError("db down")

    store._session_factory = broken
    clock.now += 31

    with caplog.at_level(logging.WARNING):
        key = await store.get_api_key(LLMProviderEnum.XAI)

    assert key.get_secret_value() == DB_KEY
    assert "could not be read" in caplog.text


# -- decrypt failures ----------------------------------------------------------


async def test_a_row_sealed_for_another_provider_fails_as_a_decrypt_error(
    factory, rows, caplog
) -> None:
    cipher = _cipher()
    # A groq ciphertext copied onto the xai row: the AAD doesn't match.
    await rows.put(LLMProviderEnum.XAI, DB_KEY, cipher=cipher, sealed_for="groq")
    store = _store(factory, cipher=cipher, env=ENV_KEY)

    with (
        patch("adapters.credentials.encrypted_store.metrics") as metrics,
        caplog.at_level(logging.ERROR),
        pytest.raises(CredentialDecryptError) as caught,
    ):
        await store.get_api_key(LLMProviderEnum.XAI)

    # Same client-facing code as a missing key; never the env key instead.
    assert caught.value.error_code == "LLM_CREDENTIAL_MISSING"
    assert caught.value.key_version == 1
    metrics.record_llm_credential_decrypt_failure.assert_called_once_with(provider="xai")
    record = next(r for r in caplog.records if r.levelno == logging.ERROR)
    assert record.provider == "xai"
    assert record.key_version == 1
    assert DB_KEY not in caplog.text


async def test_a_row_under_an_unconfigured_key_version_fails_as_a_decrypt_error(
    factory, rows
) -> None:
    await rows.put(
        LLMProviderEnum.XAI, DB_KEY, cipher=_cipher(2, keys={1: MASTER_V1, 2: MASTER_V2})
    )
    store = _store(factory, cipher=_cipher())

    with pytest.raises(CredentialDecryptError):
        await store.get_api_key(LLMProviderEnum.XAI)


# -- startup -------------------------------------------------------------------


async def test_startup_refuses_stored_rows_without_a_master_key(factory, rows) -> None:
    await rows.put(LLMProviderEnum.XAI, DB_KEY, cipher=_cipher())
    store = _store(factory, cipher=None, env=ENV_KEY)

    with pytest.raises(CredentialStorageConfigError, match="LLM_CREDENTIALS_MASTER_KEY"):
        await store.verify_startup(expected_providers=[])


async def test_startup_refuses_a_row_whose_key_version_is_not_configured(factory, rows) -> None:
    await rows.put(
        LLMProviderEnum.XAI, DB_KEY, cipher=_cipher(2, keys={1: MASTER_V1, 2: MASTER_V2})
    )
    store = _store(factory, cipher=_cipher())

    with pytest.raises(CredentialStorageConfigError, match="xai \\(key version 2\\)"):
        await store.verify_startup(expected_providers=[])


async def test_startup_accepts_rows_under_the_previous_key_version(factory, rows) -> None:
    await rows.put(LLMProviderEnum.XAI, DB_KEY, cipher=_cipher())
    store = _store(factory, cipher=_cipher(2, keys={1: MASTER_V1, 2: MASTER_V2}))

    await store.verify_startup(expected_providers=[LLMProviderEnum.XAI])

    assert (await store.get_api_key(LLMProviderEnum.XAI)).get_secret_value() == DB_KEY


async def test_startup_warns_for_a_provider_in_use_with_no_key(factory, caplog) -> None:
    store = _store(factory, cipher=_cipher())

    with caplog.at_level(logging.WARNING):
        await store.verify_startup(expected_providers=[LLMProviderEnum.GROQ])

    warning = next(r for r in caplog.records if r.levelno == logging.WARNING)
    assert warning.provider == "groq"


async def test_startup_without_rows_or_master_key_serves_env(factory) -> None:
    store = _store(factory, cipher=None, env=ENV_KEY)

    await store.verify_startup(expected_providers=[LLMProviderEnum.XAI])

    assert (await store.get_api_key(LLMProviderEnum.XAI)).get_secret_value() == ENV_KEY
