"""
A provider key, and its stored ciphertext, never reach the logs: every
logger at DEBUG (the SDK's, httpx's, httpcore's, ours) during a
successful call and a rejected one (401), for both hosted clients, with
the key read from a sealed database row.

Spans: no LLM client emits one yet; the gen_ai span (next step) gets
the same assertion when it lands.
"""

from __future__ import annotations

import base64
import json
import logging
import os
from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from adapters.clients.llm.base import LLMClient
from adapters.clients.llm.groq import GroqClient
from adapters.clients.llm.xai import XAIClient
from adapters.credentials.encrypted_store import EncryptedCredentialStore
from adapters.persistence.sqlalchemy.models.llm_provider_setting import LLMProviderSetting
from adapters.persistence.sqlalchemy.repositories.llm_provider_setting import credential_scope
from adapters.security.credential_crypto import SealedCredential, StorageCipher
from core.enums import LLMProviderEnum
from core.exceptions.client import ClientAuthenticationError
from tests.builders.adapters.clients.llm import build_llm_request

PLAINTEXT = "sk-redaction-canary-7f3a9c"

_OK = {
    "id": "r",
    "object": "chat.completion",
    "created": 0,
    "model": "m",
    "choices": [
        {"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}
    ],
    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
}


def _responder(status: int) -> httpx.MockTransport:
    def answer(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {PLAINTEXT}"
        if status == 200:
            return httpx.Response(200, json=_OK)
        return httpx.Response(status, json={"error": {"message": f"Incorrect API key {PLAINTEXT}"}})

    return httpx.MockTransport(answer)


@pytest_asyncio.fixture
async def sealed_store(
    engine: AsyncEngine,
) -> AsyncIterator[tuple[EncryptedCredentialStore, list[SealedCredential]]]:
    factory = async_sessionmaker(engine, expire_on_commit=False)
    cipher = StorageCipher(keys={1: os.urandom(32)}, current_version=1)
    providers = [LLMProviderEnum.GROQ.value, LLMProviderEnum.XAI.value]
    sealed = [cipher.encrypt(credential_scope(None, p), PLAINTEXT.encode()) for p in providers]
    rows = [
        LLMProviderSetting(
            provider=provider,
            encrypted_api_key=item.ciphertext,
            api_key_nonce=item.nonce,
            api_key_version=1,
            api_key_fingerprint=PLAINTEXT[-4:],
        )
        for provider, item in zip(providers, sealed, strict=True)
    ]
    async with factory() as session:
        session.add_all(rows)
        await session.commit()
    created = [row.id for row in rows]
    store = EncryptedCredentialStore(
        session_factory=factory, cipher=cipher, env_keys={}, ttl_seconds=30
    )
    yield store, sealed
    async with factory() as session:
        await session.execute(delete(LLMProviderSetting).where(LLMProviderSetting.id.in_(created)))
        await session.commit()


def _groq(store: EncryptedCredentialStore, status: int) -> LLMClient:
    client = GroqClient(credentials=store, model="m")
    client._client._client._transport = _responder(status)
    return client


def _xai(store: EncryptedCredentialStore, status: int) -> LLMClient:
    client = XAIClient(credentials=store, model="m", base_url="https://api.x.ai/v1", timeout_s=5)
    client._http = httpx.AsyncClient(base_url="https://api.x.ai/v1", transport=_responder(status))
    return client


def _forbidden(sealed: list[SealedCredential]) -> list[str]:
    values = [PLAINTEXT]
    for item in sealed:
        values += [item.ciphertext.hex(), base64.b64encode(item.ciphertext).decode()]
    return values


def _assert_absent(caplog: pytest.LogCaptureFixture, forbidden: list[str]) -> None:
    assert caplog.records, "nothing was logged; the check would be vacuous"
    for record in caplog.records:
        text = record.getMessage() + json.dumps(record.__dict__, default=str)
        if record.exc_info:
            text += logging.Formatter().formatException(record.exc_info)
        for value in forbidden:
            assert value not in text, f"secret material in log record from {record.name}"


@pytest.mark.parametrize("build", [_groq, _xai], ids=["groq", "xai"])
async def test_a_successful_call_logs_no_key(sealed_store, build, caplog) -> None:
    store, sealed = sealed_store
    client = build(store, 200)

    with caplog.at_level(logging.DEBUG):
        logging.getLogger("groq").setLevel(logging.DEBUG)
        try:
            await client.generate(request=build_llm_request())
        finally:
            logging.getLogger("groq").setLevel(logging.NOTSET)

    _assert_absent(caplog, _forbidden(sealed))


@pytest.mark.parametrize("build", [_groq, _xai], ids=["groq", "xai"])
async def test_a_rejected_call_logs_no_key(sealed_store, build, caplog) -> None:
    store, sealed = sealed_store
    client = build(store, 401)

    with caplog.at_level(logging.DEBUG):
        logging.getLogger("groq").setLevel(logging.DEBUG)
        try:
            with pytest.raises(ClientAuthenticationError) as caught:
                await client.generate(request=build_llm_request())
        finally:
            logging.getLogger("groq").setLevel(logging.NOTSET)

    _assert_absent(caplog, _forbidden(sealed))
    assert PLAINTEXT not in str(caught.value)
    assert PLAINTEXT not in repr(caught.value)
