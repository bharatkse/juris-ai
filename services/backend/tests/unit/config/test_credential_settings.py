"""
LLM_CREDENTIALS_* master key settings (config/security.py): 32 bytes of
base64, versioned, with an optional previous key for rotation. Errors
never echo the key.
"""

from __future__ import annotations

import base64
import os

import pytest
from pydantic import SecretStr, ValidationError

from config.security import SecuritySettings


def _key(raw: bytes | None = None) -> SecretStr:
    return SecretStr(base64.b64encode(raw if raw is not None else os.urandom(32)).decode())


def _security(**overrides: object) -> SecuritySettings:
    return SecuritySettings(JWT_SECRET_KEY=SecretStr("jwt"), **overrides)


def test_no_master_key_means_no_stored_keys() -> None:
    assert _security().llm_credential_master_keys == {}


def test_the_current_and_previous_keys_by_version() -> None:
    current, previous = os.urandom(32), os.urandom(32)

    security = _security(
        LLM_CREDENTIALS_MASTER_KEY=_key(current),
        LLM_CREDENTIALS_KEY_VERSION=2,
        LLM_CREDENTIALS_PREVIOUS_MASTER_KEY=_key(previous),
        LLM_CREDENTIALS_PREVIOUS_KEY_VERSION=1,
    )

    assert security.llm_credential_master_keys == {2: current, 1: previous}


def test_a_key_that_is_not_32_bytes_is_refused() -> None:
    short = _key(os.urandom(16))

    with pytest.raises(ValidationError, match="32 bytes") as caught:
        _security(LLM_CREDENTIALS_MASTER_KEY=short)

    assert short.get_secret_value() not in str(caught.value)


def test_a_key_that_is_not_base64_is_refused() -> None:
    with pytest.raises(ValidationError, match="base64") as caught:
        _security(LLM_CREDENTIALS_MASTER_KEY=SecretStr("not base64 at all!"))

    assert "not base64 at all!" not in str(caught.value)


def test_a_previous_key_needs_its_version() -> None:
    with pytest.raises(ValidationError, match="set together"):
        _security(LLM_CREDENTIALS_MASTER_KEY=_key(), LLM_CREDENTIALS_PREVIOUS_MASTER_KEY=_key())


def test_a_previous_key_needs_a_current_one() -> None:
    with pytest.raises(ValidationError, match="needs LLM_CREDENTIALS_MASTER_KEY"):
        _security(
            LLM_CREDENTIALS_PREVIOUS_MASTER_KEY=_key(), LLM_CREDENTIALS_PREVIOUS_KEY_VERSION=1
        )


def test_the_two_versions_must_differ() -> None:
    with pytest.raises(ValidationError, match="must differ"):
        _security(
            LLM_CREDENTIALS_MASTER_KEY=_key(),
            LLM_CREDENTIALS_KEY_VERSION=1,
            LLM_CREDENTIALS_PREVIOUS_MASTER_KEY=_key(),
            LLM_CREDENTIALS_PREVIOUS_KEY_VERSION=1,
        )


# -- transport key (CREDENTIAL_TRANSPORT_*) ----------------------------------------


def test_the_transport_keys_by_kid() -> None:
    security = _security(
        CREDENTIAL_TRANSPORT_PRIVATE_KEY=SecretStr("current-pem"),
        CREDENTIAL_TRANSPORT_KID="t2",
        CREDENTIAL_TRANSPORT_PREVIOUS_PRIVATE_KEY=SecretStr("previous-pem"),
        CREDENTIAL_TRANSPORT_PREVIOUS_KID="t1",
    )
    assert security.credential_transport_keys == {"t2": "current-pem", "t1": "previous-pem"}


@pytest.mark.parametrize(
    "overrides",
    [
        {
            "CREDENTIAL_TRANSPORT_PREVIOUS_PRIVATE_KEY": SecretStr("p"),
            "CREDENTIAL_TRANSPORT_PREVIOUS_KID": "t0",
        },
        {
            "CREDENTIAL_TRANSPORT_PRIVATE_KEY": SecretStr("c"),
            "CREDENTIAL_TRANSPORT_PREVIOUS_PRIVATE_KEY": SecretStr("p"),
        },
        {
            "CREDENTIAL_TRANSPORT_PRIVATE_KEY": SecretStr("c"),
            "CREDENTIAL_TRANSPORT_PREVIOUS_PRIVATE_KEY": SecretStr("p"),
            "CREDENTIAL_TRANSPORT_PREVIOUS_KID": "t1",
        },
        {"CREDENTIAL_TRANSPORT_KID": "has space"},
    ],
    ids=["previous-without-current", "previous-without-kid", "same-kid", "bad-kid"],
)
def test_inconsistent_transport_settings_are_refused(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError) as exc:
        _security(**overrides)
    assert "previous-pem" not in str(exc.value)
