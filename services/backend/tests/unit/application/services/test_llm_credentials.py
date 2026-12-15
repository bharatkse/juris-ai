"""
LLMCredentialService (application/services/llm_credentials.py): global keys
(admin) and users' own keys set, deleted, revoked and tested, with a real
EncryptedCredentialStore, StorageCipher and TransportKeyring over the unit
database.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import uuid
from collections.abc import AsyncIterator
from functools import cache
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from pydantic import SecretStr
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from adapters.credentials.encrypted_store import EncryptedCredentialStore
from adapters.persistence.sqlalchemy.models.llm_provider_setting import (
    LLMProviderSetting,
    LLMProviderSettingsAuditLog,
)
from adapters.persistence.sqlalchemy.models.user import User
from adapters.persistence.sqlalchemy.models.user_llm_role_setting import UserLLMRoleSetting
from adapters.security.credential_crypto import StorageCipher, TransportKeyring
from application.services.llm_credentials import LLMCredentialService
from application.services.system_settings import WriteRateLimiter
from application.services.user_llm_settings import UserRoleResolver
from config.model_catalog import ModelCapabilities
from core.credentials import CredentialSourceEnum, ProviderProbeErrorEnum
from core.enums import LLMProviderEnum
from core.exceptions.client import ClientAuthenticationError, ClientConnectionError
from core.exceptions.credentials import (
    CredentialTransportKeyError,
    LLMCredentialInUseError,
    LLMCredentialMissingError,
    LLMCredentialNotFoundError,
    LLMCredentialStorageUnconfiguredError,
    LLMCredentialVersionConflictError,
    LLMProviderInvalidError,
)
from core.exceptions.settings import SettingWriteRateLimitedError
from core.llm_roles import LLMRoleConfig
from core.request_context import bind_request_context, get_request_context
from core.runtime_config import RuntimeConfig
from wiring.llm_turn_config import UserTurnConfig

NOW = 1_765_000_000.0
NEW_KEY = "xai-new-key-0123456789-WXYZ"
ENV_KEY = "xai-env-key-BBBB2222"
USER = "user_" + "a" * 32
ADMIN = "user_" + "d" * 32
GLOBAL_KEY = "xai-global-key-GGGG7777"


@cache
def _keyring() -> TransportKeyring:
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    return TransportKeyring(keys={"t1": pem}, current_kid="t1")


def _seal(api_key: str = NEW_KEY, *, provider: str = "xai", iat: float = NOW) -> str:
    public = _keyring()._keys["t1"].public_key()
    payload = json.dumps({"provider": provider, "api_key": api_key, "iat": int(iat)})
    ciphertext = public.encrypt(
        payload.encode(),
        padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None),
    )
    return base64.b64encode(ciphertext).decode()


class _Prober:
    def __init__(self, outcome: BaseException | float | None = None) -> None:
        self.outcome = outcome
        self.calls: list[LLMProviderEnum] = []

    async def probe(self, provider: LLMProviderEnum) -> None:
        self.calls.append(provider)
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        if isinstance(self.outcome, float):
            await asyncio.sleep(self.outcome)


@pytest_asyncio.fixture
async def factory(engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    maker = async_sessionmaker(engine, expire_on_commit=False)
    yield maker


@pytest_asyncio.fixture
async def marker(factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[str]:
    """
    This test's request id. Cleanup deletes only its audit rows, and the
    xai rows it wrote: the global one (the unit database is the test's own
    SQLite, and no other test leaves one) and those of the users it used.
    """

    request_id = f"req-{uuid.uuid4().hex[:12]}"
    yield request_id
    async with factory() as session:
        await session.execute(
            delete(LLMProviderSettingsAuditLog).where(
                LLMProviderSettingsAuditLog.request_id == request_id
            )
        )
        await session.execute(
            delete(LLMProviderSetting).where(
                LLMProviderSetting.provider == "xai",
                (LLMProviderSetting.owner_user_id.is_(None))
                | (LLMProviderSetting.owner_user_id.in_([USER, OTHER])),
            )
        )
        await session.commit()


OTHER = "user_" + "b" * 32


def _store(factory, *, cipher: bool = True, env: str | None = None) -> EncryptedCredentialStore:
    return EncryptedCredentialStore(
        session_factory=factory,
        cipher=StorageCipher(keys={1: os.urandom(32)}, current_version=1) if cipher else None,
        env_keys={LLMProviderEnum.XAI: SecretStr(env) if env is not None else None},
        ttl_seconds=30,
        config=lambda: RuntimeConfig(llm_user_api_keys_enabled=True),
    )


async def _key_for(store: EncryptedCredentialStore, user_id: str | None = None) -> str:
    with bind_request_context():
        get_request_context().user_id = user_id
        return (await store.get_api_key(LLMProviderEnum.XAI)).key.get_secret_value()


async def _row(factory, owner: str | None) -> LLMProviderSetting | None:
    column = LLMProviderSetting.owner_user_id
    async with factory() as session:
        result = await session.execute(
            select(LLMProviderSetting).where(
                column.is_(None) if owner is None else column == owner,
                LLMProviderSetting.provider == "xai",
            )
        )
        return result.scalar_one_or_none()


def _service(
    session: AsyncSession,
    store: EncryptedCredentialStore,
    *,
    transport: TransportKeyring | None = None,
    prober: _Prober | None = None,
    in_use: set[LLMProviderEnum] | None = None,
    probe_timeout: float = 10.0,
    limit: int = 100,
) -> LLMCredentialService:
    return LLMCredentialService(
        session,
        store=store,
        transport=transport if transport is not None else _keyring(),
        prober=prober or _Prober(),
        providers_in_use=lambda: in_use or set(),
        limiter=WriteRateLimiter(limit=100, window_seconds=60),
        test_limiter=WriteRateLimiter(limit=limit, window_seconds=60, what="key tests"),
        clock=lambda: NOW,
        probe_timeout_seconds=probe_timeout,
    )


async def _set(service: LLMCredentialService, marker: str, **overrides: Any):
    values: dict[str, Any] = {
        "provider": "xai",
        "kid": "t1",
        "ciphertext_b64": _seal(),
        "expected_version": 0,
        "owner_user_id": None,
        "actor_user_id": ADMIN,
        "request_id": marker,
    }
    values.update(overrides)
    await service.set(**values)


async def _delete(service: LLMCredentialService, marker: str, **overrides: Any) -> None:
    values: dict[str, Any] = {
        "provider": "xai",
        "expected_version": 1,
        "owner_user_id": None,
        "actor_user_id": ADMIN,
        "request_id": marker,
    }
    values.update(overrides)
    await service.delete(**values)


async def _audit(factory, marker: str) -> list[LLMProviderSettingsAuditLog]:
    async with factory() as session:
        result = await session.execute(
            select(LLMProviderSettingsAuditLog)
            .where(LLMProviderSettingsAuditLog.request_id == marker)
            .order_by(LLMProviderSettingsAuditLog.created_at)
        )
        return list(result.scalars().all())


# -- set -----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_set_key_is_stored_sealed_audited_and_used_on_the_next_call(
    factory, marker
) -> None:
    store = _store(factory, env=ENV_KEY)
    assert await _key_for(store) == ENV_KEY

    async with factory() as session:
        service = _service(session, store)
        await _set(service, marker)
        status = await service.global_status("xai")

    assert status.source is CredentialSourceEnum.DB
    assert status.fingerprint == "WXYZ"
    assert status.version == 1
    # The cache was dropped: the next call uses the new key.
    assert await _key_for(store) == NEW_KEY

    row = await _row(factory, None)
    assert row is not None
    assert NEW_KEY.encode() not in row.encrypted_api_key
    assert row.updated_by == ADMIN
    (audit,) = await _audit(factory, marker)
    assert (
        audit.owner_user_id,
        audit.actor_user_id,
        audit.provider,
        audit.action,
        audit.api_key_fingerprint,
    ) == (None, ADMIN, "xai", "set", "WXYZ")


@pytest.mark.asyncio
async def test_replacing_a_key_needs_the_version_last_read(factory, marker) -> None:
    store = _store(factory)
    async with factory() as session:
        await _set(_service(session, store), marker)

    async with factory() as session:
        with pytest.raises(LLMCredentialVersionConflictError) as exc:
            await _set(_service(session, store), marker, ciphertext_b64=_seal("xai-other-key-0000"))
    assert exc.value.details == {"provider": "xai", "expected_version": 0, "current_version": 1}

    async with factory() as session:
        service = _service(session, store)
        await _set(service, marker, ciphertext_b64=_seal("xai-other-key-1111"), expected_version=1)
        status = await service.global_status("xai")
    assert (status.version, status.fingerprint) == (2, "1111")
    assert [row.action for row in await _audit(factory, marker)] == ["set", "set"]


@pytest.mark.asyncio
async def test_a_key_sealed_for_another_provider_is_refused_and_nothing_stored(
    factory, marker
) -> None:
    store = _store(factory)
    async with factory() as session:
        with pytest.raises(CredentialTransportKeyError) as exc:
            await _set(_service(session, store), marker, ciphertext_b64=_seal(provider="groq"))
    assert exc.value.details == {"reason": "wrong_provider"}

    assert await _row(factory, None) is None
    assert await _audit(factory, marker) == []


@pytest.mark.asyncio
async def test_a_stale_payload_is_refused(factory, marker) -> None:
    async with factory() as session:
        with pytest.raises(CredentialTransportKeyError) as exc:
            await _set(
                _service(session, _store(factory)), marker, ciphertext_b64=_seal(iat=NOW - 301)
            )
    assert exc.value.details == {"reason": "expired"}


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["local", "openai", "x" * 200])
async def test_a_provider_without_keys_is_refused(factory, marker, provider: str) -> None:
    async with factory() as session:
        with pytest.raises(LLMProviderInvalidError):
            await _set(_service(session, _store(factory)), marker, provider=provider)


@pytest.mark.asyncio
@pytest.mark.parametrize("missing", ["transport", "master"])
async def test_setting_needs_both_the_transport_and_the_master_key(
    factory, marker, missing: str
) -> None:
    store = _store(factory, cipher=missing != "master")
    keyring = None if missing == "transport" else _keyring()
    async with factory() as session:
        service = LLMCredentialService(
            session,
            store=store,
            transport=keyring,
            prober=_Prober(),
            providers_in_use=set,
            clock=lambda: NOW,
        )
        with pytest.raises(LLMCredentialStorageUnconfiguredError):
            service.transport_key()
        with pytest.raises(LLMCredentialStorageUnconfiguredError):
            await _set(service, marker)


@pytest.mark.asyncio
async def test_writes_log_neither_the_key_nor_its_ciphertext(factory, marker, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    sealed = _seal()
    store = _store(factory)
    async with factory() as session:
        await _set(_service(session, store), marker, ciphertext_b64=sealed)
    row = await _row(factory, None)
    assert row is not None
    stored = base64.b64encode(row.encrypted_api_key).decode()
    async with factory() as session:
        await _delete(_service(session, store), marker)

    logged = "\n".join(f"{record.getMessage()} {record.__dict__}" for record in caplog.records)
    for secret in (NEW_KEY, sealed, stored, NEW_KEY[:-4]):
        assert secret not in logged


# -- delete --------------------------------------------------------------------


@pytest.mark.asyncio
async def test_deleting_falls_back_to_env_and_is_audited(factory, marker) -> None:
    store = _store(factory, env=ENV_KEY)
    async with factory() as session:
        await _set(_service(session, store), marker)
    async with factory() as session:
        service = _service(session, store, in_use={LLMProviderEnum.XAI})
        await _delete(service, marker)
        status = await service.global_status("xai")

    assert status.source is CredentialSourceEnum.ENV
    assert await _key_for(store) == ENV_KEY
    assert [(a.action, a.api_key_fingerprint) for a in await _audit(factory, marker)] == [
        ("set", "WXYZ"),
        ("delete", "WXYZ"),
    ]


@pytest.mark.asyncio
async def test_a_key_in_use_with_no_env_fallback_is_not_deleted(factory, marker) -> None:
    store = _store(factory)
    async with factory() as session:
        await _set(_service(session, store), marker)
    async with factory() as session:
        with pytest.raises(LLMCredentialInUseError):
            await _delete(_service(session, store, in_use={LLMProviderEnum.XAI}), marker)
    assert await _key_for(store) == NEW_KEY


@pytest.mark.asyncio
async def test_a_key_not_in_use_is_deleted_even_without_env(factory, marker) -> None:
    store = _store(factory)
    async with factory() as session:
        await _set(_service(session, store), marker)
    async with factory() as session:
        service = _service(session, store)
        await _delete(service, marker)
        status = await service.global_status("xai")
    assert status.source is CredentialSourceEnum.NONE
    with pytest.raises(LLMCredentialMissingError):
        await _key_for(store)


@pytest.mark.asyncio
async def test_a_stale_delete_is_a_conflict(factory, marker) -> None:
    store = _store(factory)
    async with factory() as session:
        await _set(_service(session, store), marker)
    async with factory() as session:
        with pytest.raises(LLMCredentialVersionConflictError):
            await _delete(_service(session, store), marker, expected_version=7)
    assert [a.action for a in await _audit(factory, marker)] == ["set"]


# -- a user's own key ------------------------------------------------------------


async def _set_own(factory, store, marker: str, user: str = USER, key: str = NEW_KEY) -> None:
    async with factory() as session:
        await _set(
            _service(session, store),
            marker,
            ciphertext_b64=_seal(key),
            owner_user_id=user,
            actor_user_id=user,
        )


@pytest.mark.asyncio
async def test_a_users_key_is_sealed_to_them_and_used_only_for_them(factory, marker) -> None:
    store = _store(factory, env=ENV_KEY)
    await _set_own(factory, store, marker)

    assert await _key_for(store, USER) == NEW_KEY
    assert await _key_for(store, OTHER) == ENV_KEY
    assert await _key_for(store, None) == ENV_KEY
    status = await store.user_status(USER, LLMProviderEnum.XAI)
    assert (status.has_own_key, status.fingerprint, status.version) == (True, "WXYZ", 1)
    (audit,) = await _audit(factory, marker)
    assert (audit.owner_user_id, audit.actor_user_id, audit.action) == (USER, USER, "set")


@pytest.mark.asyncio
async def test_a_users_key_moved_to_another_user_does_not_decrypt(factory, marker) -> None:
    """The AAD is "<owner>:<provider>": a row copied to another owner fails."""

    store = _store(factory, env=ENV_KEY)
    await _set_own(factory, store, marker)
    source = await _row(factory, USER)
    assert source is not None
    async with factory() as session:
        session.add(
            LLMProviderSetting(
                owner_user_id=OTHER,
                provider="xai",
                encrypted_api_key=source.encrypted_api_key,
                api_key_nonce=source.api_key_nonce,
                api_key_version=source.api_key_version,
                api_key_fingerprint=source.api_key_fingerprint,
            )
        )
        await session.commit()

    with pytest.raises(LLMCredentialMissingError):
        await _key_for(store, OTHER)


@pytest.mark.asyncio
async def test_deleting_an_own_key_in_use_is_allowed_with_a_global_fallback(
    factory, marker
) -> None:
    store = _store(factory)
    async with factory() as session:
        await _set(_service(session, store), marker, ciphertext_b64=_seal(GLOBAL_KEY))
    await _set_own(factory, store, marker)

    async with factory() as session:
        await _delete(
            _service(session, store, in_use={LLMProviderEnum.XAI}),
            marker,
            owner_user_id=USER,
            actor_user_id=USER,
        )

    assert await _key_for(store, USER) == GLOBAL_KEY


@pytest.mark.asyncio
async def test_deleting_an_own_key_in_use_with_no_global_or_env_key_is_refused(
    factory, marker
) -> None:
    store = _store(factory)
    await _set_own(factory, store, marker)

    async with factory() as session:
        with pytest.raises(LLMCredentialInUseError):
            await _delete(
                _service(session, store, in_use={LLMProviderEnum.XAI}),
                marker,
                owner_user_id=USER,
                actor_user_id=USER,
            )
    assert await _key_for(store, USER) == NEW_KEY


@pytest.mark.asyncio
async def test_deleting_an_own_key_not_in_use_is_allowed_with_nothing_behind_it(
    factory, marker
) -> None:
    store = _store(factory)
    await _set_own(factory, store, marker)

    async with factory() as session:
        await _delete(_service(session, store), marker, owner_user_id=USER, actor_user_id=USER)

    with pytest.raises(LLMCredentialMissingError):
        await _key_for(store, USER)


@pytest.mark.asyncio
async def test_an_admin_revokes_a_users_key_audited_as_the_admin(factory, marker) -> None:
    store = _store(factory)
    await _set_own(factory, store, marker)

    async with factory() as session:
        # Never refused as in use: incident response.
        await _service(session, store, in_use={LLMProviderEnum.XAI}).revoke(
            provider="xai", owner_user_id=USER, actor_user_id=ADMIN, request_id=marker
        )

    assert await _row(factory, USER) is None
    revoked = (await _audit(factory, marker))[-1]
    assert (revoked.owner_user_id, revoked.actor_user_id, revoked.action) == (
        USER,
        ADMIN,
        "delete",
    )
    assert revoked.api_key_fingerprint == "WXYZ"


@pytest.mark.asyncio
async def test_revoking_a_key_that_is_not_there_is_not_found(factory, marker) -> None:
    async with factory() as session:
        with pytest.raises(LLMCredentialNotFoundError):
            await _service(session, _store(factory)).revoke(
                provider="xai", owner_user_id=OTHER, actor_user_id=ADMIN, request_id=marker
            )


@pytest.mark.asyncio
async def test_admins_list_users_keys_without_key_material(factory, marker) -> None:
    store = _store(factory)
    user = User(email=f"keys-{uuid.uuid4().hex}@example.com", password_hash="x")
    async with factory() as session:
        session.add(user)
        await session.commit()
    try:
        async with factory() as session:
            await _set(_service(session, store), marker, ciphertext_b64=_seal(GLOBAL_KEY))
        await _set_own(factory, store, marker, user=user.id)

        async with factory() as session:
            rows, total = await _service(session, store).user_keys(offset=0, limit=100)
    finally:
        async with factory() as session:
            await session.execute(
                delete(LLMProviderSetting).where(LLMProviderSetting.owner_user_id == user.id)
            )
            await session.execute(delete(User).where(User.id == user.id))
            await session.commit()

    mine = [row for row in rows if row.user_id == user.id]
    assert total >= 1
    assert [(row.email, row.provider, row.api_key_fingerprint) for row in mine] == [
        (user.email, "xai", "WXYZ")
    ]
    # Never the global key, never any key material.
    assert all(row.user_id for row in rows)
    assert not {"encrypted_api_key", "api_key_nonce"} & set(type(mine[0]).__slots__)


# -- test ------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("outcome", "ok", "error"),
    [
        (None, True, None),
        (ClientAuthenticationError(), False, ProviderProbeErrorEnum.AUTH_FAILED),
        (
            LLMCredentialMissingError(provider="xai"),
            False,
            ProviderProbeErrorEnum.CREDENTIAL_MISSING,
        ),
        (ClientConnectionError(), False, ProviderProbeErrorEnum.UNREACHABLE),
    ],
    ids=["ok", "rejected", "no-key", "unreachable"],
)
async def test_a_key_test_reports_a_code_never_the_provider_text(
    factory, outcome, ok: bool, error
) -> None:
    prober = _Prober(outcome)
    async with factory() as session:
        result = await _service(session, _store(factory), prober=prober).test(
            provider="xai", user_id=USER
        )
    assert (result.ok, result.error_code) == (ok, error)
    assert prober.calls == [LLMProviderEnum.XAI]


@pytest.mark.asyncio
async def test_a_key_test_is_cut_off_at_its_timeout(factory) -> None:
    async with factory() as session:
        result = await _service(
            session, _store(factory), prober=_Prober(5.0), probe_timeout=0.05
        ).test(provider="xai", user_id=USER)
    assert (result.ok, result.error_code) == (False, ProviderProbeErrorEnum.TIMEOUT)
    assert result.latency_ms < 1000


@pytest.mark.asyncio
async def test_key_tests_are_rate_limited(factory) -> None:
    async with factory() as session:
        service = _service(session, _store(factory), limit=2)
        await service.test(provider="xai", user_id=USER)
        await service.test(provider="xai", user_id=USER)
        with pytest.raises(SettingWriteRateLimitedError) as exc:
            await service.test(provider="xai", user_id=USER)
    assert "Too many key tests" in exc.value.message


@pytest.mark.asyncio
async def test_the_transport_key_is_the_public_jwk(factory) -> None:
    async with factory() as session:
        view = _service(session, _store(factory)).transport_key()
    assert (view.kid, view.alg) == ("t1", "RSA-OAEP-256")
    assert set(view.public_key_jwk) == {"kty", "kid", "alg", "use", "key_ops", "n", "e"}


@pytest.mark.asyncio
async def test_after_a_revoke_the_users_next_turn_falls_back_to_the_global_role(
    factory, marker
) -> None:
    """
    Revocation is never refused as in use: the user's choice on that
    provider loses its key, so their next turn runs on the global role
    (resolve_user_role, NO_KEY) instead of failing.
    """

    global_query = LLMRoleConfig(provider="groq", model="openai/gpt-oss-120b")
    runtime = SimpleNamespace(
        snapshot=AsyncMock(
            return_value=RuntimeConfig(
                llm_query=global_query,
                llm_user_overrides_enabled=True,
                llm_user_api_keys_enabled=True,
            )
        ),
        effective=lambda: {
            "llm.routing": SimpleNamespace(source="env"),
            "llm.query": SimpleNamespace(source="db"),
        },
    )
    store = _store(factory)
    catalog = {"xai": {"grok-4.7": ModelCapabilities(supports_structured_output=True)}}
    turn_config = UserTurnConfig(
        runtime=runtime,  # type: ignore[arg-type]
        resolver=UserRoleResolver(catalog=catalog, keys=store),
        session_factory=factory,
    )

    async def next_turn() -> RuntimeConfig:
        with bind_request_context() as context:
            context.user_id = USER
            return await turn_config()

    await _set_own(factory, store, marker)
    async with factory() as session:
        session.add(
            UserLLMRoleSetting(user_id=USER, role="query", provider="xai", model="grok-4.7")
        )
        await session.commit()
    try:
        assert (await next_turn()).llm_query.model == "grok-4.7"

        async with factory() as session:
            await _service(session, store, in_use={LLMProviderEnum.XAI}).revoke(
                provider="xai", owner_user_id=USER, actor_user_id=ADMIN, request_id=marker
            )

        assert (await next_turn()).llm_query == global_query
    finally:
        async with factory() as session:
            await session.execute(
                delete(UserLLMRoleSetting).where(UserLLMRoleSetting.user_id == USER)
            )
            await session.commit()
