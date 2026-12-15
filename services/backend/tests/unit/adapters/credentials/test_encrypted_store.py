"""
EncryptedCredentialStore on the unit-test SQLite database: the key for a
call (the user's own while llm.user_api_keys_enabled, then global, then
env), a fresh decrypt on every call (no plaintext cache), invalidation per
owner, decrypt failures (a key moved to another owner or provider fails its
AAD), and the startup checks over every row.
"""

from __future__ import annotations

import logging
import os
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from unittest.mock import patch

import pytest
import pytest_asyncio
from pydantic import SecretStr
from sqlalchemy import Select, delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from adapters.credentials.encrypted_store import EncryptedCredentialStore
from adapters.persistence.sqlalchemy.models.llm_provider_setting import LLMProviderSetting
from adapters.persistence.sqlalchemy.repositories.llm_provider_setting import credential_scope
from adapters.security.credential_crypto import StorageCipher
from core.credentials import CredentialSourceEnum, KeySourceEnum, without_user_keys
from core.enums import LLMProviderEnum
from core.exceptions.credentials import (
    CredentialDecryptError,
    CredentialStorageConfigError,
    LLMCredentialMissingError,
)
from core.request_context import bind_request_context, get_request_context
from core.runtime_config import RuntimeConfig

MASTER_V1 = os.urandom(32)
MASTER_V2 = os.urandom(32)
DB_KEY = "xai-stored-key-AAAA1111"
ENV_KEY = "xai-env-key-BBBB2222"
ALICE_KEY = "xai-alice-key-DDDD4444"
BOB_KEY = "xai-bob-key-EEEE5555"
XAI = LLMProviderEnum.XAI


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class _Flags:
    """The turn's llm.user_api_keys_enabled, switchable mid-test."""

    def __init__(self, *, user_keys: bool = True) -> None:
        self.user_keys = user_keys

    def __call__(self) -> RuntimeConfig:
        return RuntimeConfig(llm_user_api_keys_enabled=self.user_keys)


class _Rows:
    """Writes sealed rows and deletes only the ones it wrote (by id)."""

    def __init__(self, factory: async_sessionmaker[AsyncSession]) -> None:
        self._factory = factory
        self.created: set[str] = set()

    async def put(
        self,
        provider: LLMProviderEnum,
        key: str,
        *,
        cipher: StorageCipher,
        owner: str | None = None,
        sealed_for: str | None = None,
        version: int = 1,
    ) -> None:
        sealed = cipher.encrypt(sealed_for or credential_scope(owner, provider.value), key.encode())
        async with self._factory() as session:
            existing = [
                row
                for row in (await session.execute(_select(owner, provider))).scalars()
                if row.id in self.created
            ]
            row = existing[0] if existing else LLMProviderSetting(owner_user_id=owner)
            row.provider = provider.value
            row.encrypted_api_key = sealed.ciphertext
            row.api_key_nonce = sealed.nonce
            row.api_key_version = sealed.key_version
            row.api_key_fingerprint = key[-4:]
            row.version = version
            session.add(row)
            await session.commit()
            self.created.add(row.id)

    async def cleanup(self) -> None:
        if not self.created:
            return
        async with self._factory() as session:
            await session.execute(
                delete(LLMProviderSetting).where(LLMProviderSetting.id.in_(self.created))
            )
            await session.commit()


def _select(owner: str | None, provider: LLMProviderEnum) -> Select[tuple[LLMProviderSetting]]:
    column = LLMProviderSetting.owner_user_id
    return select(LLMProviderSetting).where(
        column.is_(None) if owner is None else column == owner,
        LLMProviderSetting.provider == provider.value,
    )


@pytest_asyncio.fixture
async def factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


@pytest_asyncio.fixture
async def rows(factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[_Rows]:
    writer = _Rows(factory)
    yield writer
    await writer.cleanup()


@pytest.fixture
def alice() -> str:
    return f"user-alice-{uuid.uuid4().hex}"


@pytest.fixture
def bob() -> str:
    return f"user-bob-{uuid.uuid4().hex}"


@contextmanager
def _as_user(user_id: str | None) -> Iterator[None]:
    with bind_request_context():
        get_request_context().user_id = user_id
        yield


def _cipher(current: int = 1, *, keys: dict[int, bytes] | None = None) -> StorageCipher:
    return StorageCipher(keys=keys or {1: MASTER_V1}, current_version=current)


def _store(
    factory: async_sessionmaker[AsyncSession],
    *,
    cipher: StorageCipher | None = None,
    env: str | None = None,
    clock: _Clock | None = None,
    flags: _Flags | None = None,
) -> EncryptedCredentialStore:
    return EncryptedCredentialStore(
        session_factory=factory,
        cipher=cipher,
        env_keys={XAI: SecretStr(env) if env is not None else None},
        ttl_seconds=30,
        clock=clock or _Clock(),
        config=flags or _Flags(),
    )


async def _key(store: EncryptedCredentialStore, user_id: str | None = None) -> tuple[str, str]:
    with _as_user(user_id):
        resolved = await store.get_api_key(XAI)
    return resolved.key.get_secret_value(), resolved.source.value


# -- global and env --------------------------------------------------------------


async def test_a_stored_global_key_wins_over_env(factory, rows) -> None:
    cipher = _cipher()
    await rows.put(XAI, DB_KEY, cipher=cipher)
    store = _store(factory, cipher=cipher, env=ENV_KEY)

    status = await store.status(XAI)

    assert await _key(store) == (DB_KEY, "global")
    assert status.source is CredentialSourceEnum.DB
    assert status.fingerprint == "1111"
    assert status.version == 1


async def test_env_is_the_fallback_without_a_stored_key(factory) -> None:
    store = _store(factory, cipher=_cipher(), env=ENV_KEY)

    assert await _key(store) == (ENV_KEY, "env")
    assert (await store.status(XAI)).source is CredentialSourceEnum.ENV


async def test_no_key_anywhere_is_a_missing_credential(factory) -> None:
    store = _store(factory, cipher=_cipher())

    with pytest.raises(LLMCredentialMissingError) as caught:
        await store.get_api_key(XAI)

    assert caught.value.error_code == "LLM_CREDENTIAL_MISSING"
    assert caught.value.status_code == 503
    assert (await store.status(XAI)).configured is False


async def test_an_empty_env_value_is_no_key(factory) -> None:
    store = _store(factory, cipher=_cipher(), env="")

    assert (await store.status(XAI)).source is CredentialSourceEnum.NONE


# -- a user's own key --------------------------------------------------------------


async def test_a_users_own_key_wins_over_global_and_env(factory, rows, alice) -> None:
    cipher = _cipher()
    await rows.put(XAI, DB_KEY, cipher=cipher)
    await rows.put(XAI, ALICE_KEY, cipher=cipher, owner=alice)
    store = _store(factory, cipher=cipher, env=ENV_KEY)

    assert await _key(store, alice) == (ALICE_KEY, "user")


async def test_a_users_key_is_never_used_for_another_user(factory, rows, alice, bob) -> None:
    cipher = _cipher()
    await rows.put(XAI, ALICE_KEY, cipher=cipher, owner=alice)
    await rows.put(XAI, BOB_KEY, cipher=cipher, owner=bob)
    store = _store(factory, cipher=cipher, env=ENV_KEY)

    assert await _key(store, alice) == (ALICE_KEY, "user")
    assert await _key(store, bob) == (BOB_KEY, "user")
    assert await _key(store, f"user-carol-{uuid.uuid4().hex}") == (ENV_KEY, "env")


async def test_a_call_with_no_user_never_uses_a_users_key(factory, rows, alice) -> None:
    """Background work with no user (startup, scripts): global, then env."""

    cipher = _cipher()
    await rows.put(XAI, ALICE_KEY, cipher=cipher, owner=alice)
    store = _store(factory, cipher=cipher, env=ENV_KEY)

    assert await _key(store, None) == (ENV_KEY, "env")


async def test_user_keys_are_ignored_while_the_flag_is_off(factory, rows, alice) -> None:
    cipher, flags = _cipher(), _Flags(user_keys=False)
    await rows.put(XAI, ALICE_KEY, cipher=cipher, owner=alice)
    store = _store(factory, cipher=cipher, env=ENV_KEY, flags=flags)

    assert await _key(store, alice) == (ENV_KEY, "env")
    # Not deleted: switching the flag back on uses the key again.
    flags.user_keys = True
    assert await _key(store, alice) == (ALICE_KEY, "user")


async def test_without_user_keys_skips_the_users_key(factory, rows, alice) -> None:
    cipher = _cipher()
    await rows.put(XAI, DB_KEY, cipher=cipher)
    await rows.put(XAI, ALICE_KEY, cipher=cipher, owner=alice)
    store = _store(factory, cipher=cipher)

    with _as_user(alice), without_user_keys():
        resolved = await store.get_api_key(XAI)

    assert resolved.key.get_secret_value() == DB_KEY
    assert resolved.source is KeySourceEnum.GLOBAL


async def test_user_status_shows_the_own_key_and_the_fallback(factory, rows, alice) -> None:
    cipher = _cipher()
    await rows.put(XAI, ALICE_KEY, cipher=cipher, owner=alice, version=3)
    store = _store(factory, cipher=cipher)

    status = await store.user_status(alice, XAI)

    assert status.has_own_key is True
    assert status.fingerprint == "4444"
    assert status.version == 3
    assert status.global_available is False


# -- no plaintext cache --------------------------------------------------------


async def test_every_call_decrypts_again(factory, rows, alice) -> None:
    cipher = _cipher()
    await rows.put(XAI, DB_KEY, cipher=cipher)
    await rows.put(XAI, ALICE_KEY, cipher=cipher, owner=alice)
    store = _store(factory, cipher=cipher)

    with patch.object(
        StorageCipher, "decrypt", autospec=True, side_effect=StorageCipher.decrypt
    ) as spy:
        await _key(store)
        await _key(store)
        await _key(store, alice)
        await _key(store, alice)

    assert spy.call_count == 4


async def test_the_store_keeps_no_plaintext(factory, rows, alice) -> None:
    cipher = _cipher()
    await rows.put(XAI, DB_KEY, cipher=cipher)
    await rows.put(XAI, ALICE_KEY, cipher=cipher, owner=alice)
    store = _store(factory, cipher=cipher)

    await _key(store)
    await _key(store, alice)

    held = repr(vars(store)) + repr(store._global) + repr(store._users)
    for plaintext in (DB_KEY, ALICE_KEY):
        assert plaintext not in held
        assert plaintext not in repr(store)


async def test_a_changed_key_is_used_on_the_next_call_once_notified(factory, rows, alice) -> None:
    cipher = _cipher()
    await rows.put(XAI, DB_KEY, cipher=cipher)
    await rows.put(XAI, ALICE_KEY, cipher=cipher, owner=alice)
    store = _store(factory, cipher=cipher)
    assert await _key(store) == (DB_KEY, "global")
    assert await _key(store, alice) == (ALICE_KEY, "user")

    await rows.put(XAI, "xai-new-global-CCCC3333", cipher=cipher, version=2)
    await rows.put(XAI, "xai-new-alice-FFFF6666", cipher=cipher, owner=alice, version=2)
    # Cached sealed rows until each write is notified...
    assert await _key(store) == (DB_KEY, "global")
    assert await _key(store, alice) == (ALICE_KEY, "user")

    # ...and a notification drops only its own row.
    store.invalidate(credential_scope(alice, "xai"))
    assert await _key(store, alice) == ("xai-new-alice-FFFF6666", "user")
    assert await _key(store) == (DB_KEY, "global")
    store.invalidate(credential_scope(None, "xai"))
    assert await _key(store) == ("xai-new-global-CCCC3333", "global")


async def test_a_deleted_own_key_falls_back_once_notified(factory, rows, alice) -> None:
    cipher = _cipher()
    await rows.put(XAI, ALICE_KEY, cipher=cipher, owner=alice)
    store = _store(factory, cipher=cipher, env=ENV_KEY)
    assert await _key(store, alice) == (ALICE_KEY, "user")

    await rows.cleanup()
    store.invalidate(credential_scope(alice, "xai"))

    assert await _key(store, alice) == (ENV_KEY, "env")


async def test_cached_rows_expire_after_the_ttl(factory, rows, alice) -> None:
    cipher, clock = _cipher(), _Clock()
    store = _store(factory, cipher=cipher, env=ENV_KEY, clock=clock)
    assert await _key(store) == (ENV_KEY, "env")
    assert await _key(store, alice) == (ENV_KEY, "env")

    await rows.put(XAI, DB_KEY, cipher=cipher)
    await rows.put(XAI, ALICE_KEY, cipher=cipher, owner=alice)
    clock.now += 31

    assert await _key(store) == (DB_KEY, "global")
    assert await _key(store, alice) == (ALICE_KEY, "user")


async def test_an_unreadable_table_keeps_the_last_rows(factory, rows, alice, caplog) -> None:
    cipher, clock = _cipher(), _Clock()
    await rows.put(XAI, DB_KEY, cipher=cipher)
    await rows.put(XAI, ALICE_KEY, cipher=cipher, owner=alice)
    store = _store(factory, cipher=cipher, clock=clock)
    await _key(store)
    await _key(store, alice)

    def broken() -> AsyncSession:
        raise ConnectionError("db down")

    store._session_factory = broken
    clock.now += 31

    with caplog.at_level(logging.WARNING):
        assert await _key(store) == (DB_KEY, "global")
        assert await _key(store, alice) == (ALICE_KEY, "user")

    assert "could not be read" in caplog.text


# -- decrypt failures: the AAD binds a key to its owner and provider ------------------


async def test_a_row_sealed_for_another_provider_fails_as_a_decrypt_error(
    factory, rows, caplog
) -> None:
    cipher = _cipher()
    # A groq ciphertext copied onto the xai row: the AAD doesn't match.
    await rows.put(XAI, DB_KEY, cipher=cipher, sealed_for=credential_scope(None, "groq"))
    store = _store(factory, cipher=cipher, env=ENV_KEY)

    with (
        patch("adapters.credentials.encrypted_store.metrics") as metrics,
        caplog.at_level(logging.ERROR),
        pytest.raises(CredentialDecryptError) as caught,
    ):
        await store.get_api_key(XAI)

    # Same client-facing code as a missing key; never the env key instead.
    assert caught.value.error_code == "LLM_CREDENTIAL_MISSING"
    assert caught.value.key_version == 1
    assert caught.value.own_key is False
    metrics.record_llm_credential_decrypt_failure.assert_called_once_with(provider="xai")
    record = next(r for r in caplog.records if r.levelno == logging.ERROR)
    assert record.provider == "xai"
    assert record.key_version == 1
    assert DB_KEY not in caplog.text


async def test_a_users_key_moved_to_another_user_fails_its_aad(factory, rows, alice, bob) -> None:
    cipher = _cipher()
    # Alice's ciphertext written onto Bob's row.
    await rows.put(
        XAI, ALICE_KEY, cipher=cipher, owner=bob, sealed_for=credential_scope(alice, "xai")
    )
    store = _store(factory, cipher=cipher, env=ENV_KEY)

    with _as_user(bob), pytest.raises(CredentialDecryptError) as caught:
        await store.get_api_key(XAI)

    assert caught.value.own_key is True


async def test_a_users_key_moved_to_the_global_row_fails_its_aad(factory, rows, alice) -> None:
    cipher = _cipher()
    await rows.put(XAI, ALICE_KEY, cipher=cipher, sealed_for=credential_scope(alice, "xai"))
    store = _store(factory, cipher=cipher, env=ENV_KEY)

    with pytest.raises(CredentialDecryptError) as caught:
        await store.get_api_key(XAI)

    assert caught.value.own_key is False


async def test_a_row_under_an_unconfigured_key_version_fails_as_a_decrypt_error(
    factory, rows
) -> None:
    await rows.put(XAI, DB_KEY, cipher=_cipher(2, keys={1: MASTER_V1, 2: MASTER_V2}))
    store = _store(factory, cipher=_cipher())

    with pytest.raises(CredentialDecryptError):
        await store.get_api_key(XAI)


# -- startup -------------------------------------------------------------------


async def test_startup_refuses_stored_rows_without_a_master_key(factory, rows) -> None:
    await rows.put(XAI, DB_KEY, cipher=_cipher())
    store = _store(factory, cipher=None, env=ENV_KEY)

    with pytest.raises(CredentialStorageConfigError, match="LLM_CREDENTIALS_MASTER_KEY"):
        await store.verify_startup(expected_providers=[])


async def test_startup_refuses_a_users_row_without_a_master_key(factory, rows, alice) -> None:
    await rows.put(XAI, ALICE_KEY, cipher=_cipher(), owner=alice)
    store = _store(factory, cipher=None, env=ENV_KEY)

    with pytest.raises(CredentialStorageConfigError, match="LLM_CREDENTIALS_MASTER_KEY"):
        await store.verify_startup(expected_providers=[])


async def test_startup_refuses_a_row_whose_key_version_is_not_configured(factory, rows) -> None:
    await rows.put(XAI, DB_KEY, cipher=_cipher(2, keys={1: MASTER_V1, 2: MASTER_V2}))
    store = _store(factory, cipher=_cipher())

    with pytest.raises(CredentialStorageConfigError, match="global xai \\(key version 2\\)"):
        await store.verify_startup(expected_providers=[])


async def test_startup_refuses_a_users_row_whose_key_version_is_not_configured(
    factory, rows, alice
) -> None:
    await rows.put(
        XAI, ALICE_KEY, cipher=_cipher(2, keys={1: MASTER_V1, 2: MASTER_V2}), owner=alice
    )
    store = _store(factory, cipher=_cipher())

    with pytest.raises(CredentialStorageConfigError, match="user keys xai \\(key version 2\\)"):
        await store.verify_startup(expected_providers=[])


async def test_startup_accepts_rows_under_the_previous_key_version(factory, rows) -> None:
    await rows.put(XAI, DB_KEY, cipher=_cipher())
    store = _store(factory, cipher=_cipher(2, keys={1: MASTER_V1, 2: MASTER_V2}))

    await store.verify_startup(expected_providers=[XAI])

    assert await _key(store) == (DB_KEY, "global")


async def test_startup_warns_for_a_provider_in_use_with_no_key(factory, caplog) -> None:
    store = _store(factory, cipher=_cipher())

    with caplog.at_level(logging.WARNING):
        await store.verify_startup(expected_providers=[LLMProviderEnum.GROQ])

    warning = next(r for r in caplog.records if r.levelno == logging.WARNING)
    assert warning.provider == "groq"


async def test_startup_without_rows_or_master_key_serves_env(factory) -> None:
    store = _store(factory, cipher=None, env=ENV_KEY)

    await store.verify_startup(expected_providers=[XAI])

    assert await _key(store) == (ENV_KEY, "env")
