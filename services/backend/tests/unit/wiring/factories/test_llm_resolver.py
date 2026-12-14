"""
Provider wiring (wiring/factories/llm_resolver.py): the credential store
the hosted clients share, the xAI client only when XAI_MODEL is set, and
the providers checked for a key at startup.
"""

from __future__ import annotations

import base64
import os

from pydantic import SecretStr

from adapters.clients.llm.xai import XAIClient
from config import AppSettings, LLMSettings, Settings
from config.security import SecuritySettings
from core.enums import EnvironmentEnum, LLMProviderEnum
from tests.unit.fixtures.adapters.credentials import StaticCredentialStore
from wiring.factories.llm_resolver import (
    build_credential_store,
    build_llm_resolver,
    hosted_providers_in_use,
)


def _settings(**llm: object) -> Settings:
    return Settings(
        app=AppSettings(ENVIRONMENT=EnvironmentEnum.TESTING),
        security=SecuritySettings(
            JWT_SECRET_KEY=SecretStr("jwt"),
            LLM_CREDENTIALS_MASTER_KEY=SecretStr(base64.b64encode(os.urandom(32)).decode()),
        ),
        llm=LLMSettings(**llm),
    )


def test_no_xai_client_without_a_model() -> None:
    resolver = build_llm_resolver(settings=_settings(), credentials=StaticCredentialStore())

    assert not resolver.supports(LLMProviderEnum.XAI)


def test_the_xai_client_shares_the_given_store() -> None:
    store = StaticCredentialStore()

    resolver = build_llm_resolver(settings=_settings(XAI_MODEL="grok-x"), credentials=store)

    client = resolver.get(LLMProviderEnum.XAI)
    assert isinstance(client, XAIClient)
    assert client.model == "grok-x"
    assert client._credentials is store
    assert resolver.get(LLMProviderEnum.GROQ)._credentials is store


def test_the_store_seals_with_the_configured_master_key_and_reads_env() -> None:
    store = build_credential_store(settings=_settings(XAI_API_KEY=SecretStr("xai-env")))

    assert store._cipher is not None
    assert store._cipher.current_version == 1
    assert LLMProviderEnum.XAI in store._env_keys


def test_groq_and_the_planner_failover_need_a_key() -> None:
    assert hosted_providers_in_use(_settings(PLANNER_FAILOVER_PROVIDER="groq")) == {
        LLMProviderEnum.GROQ
    }
    assert hosted_providers_in_use(_settings(PLANNER_FAILOVER_PROVIDER="")) == {
        LLMProviderEnum.GROQ
    }
