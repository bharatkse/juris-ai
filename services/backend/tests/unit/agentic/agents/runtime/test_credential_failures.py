"""
A missing or undecryptable provider key in a chat turn takes the same
path as any provider failure: the agent answers with the
provider-unavailable sentence, never a raw 500. Both carry the
LLM_CREDENTIAL_MISSING code (503) when they reach the API instead.
"""

from __future__ import annotations

from agentic.agents.runtime.execution import llm_failure_message
from agentic.agents.runtime.lifecycle.termination import PROVIDER_UNAVAILABLE_MESSAGE
from core.exceptions.credentials import CredentialDecryptError, LLMCredentialMissingError


def test_a_missing_key_reads_as_the_provider_being_unavailable() -> None:
    error = LLMCredentialMissingError(provider="xai")

    assert llm_failure_message(error) == PROVIDER_UNAVAILABLE_MESSAGE
    assert (error.status_code, error.error_code) == (503, "LLM_CREDENTIAL_MISSING")


def test_an_undecryptable_key_takes_the_same_path() -> None:
    error = CredentialDecryptError(provider="xai", key_version=3)

    assert llm_failure_message(error) == PROVIDER_UNAVAILABLE_MESSAGE
    assert (error.status_code, error.error_code) == (503, "LLM_CREDENTIAL_MISSING")
    assert error.message == LLMCredentialMissingError(provider="xai").message
