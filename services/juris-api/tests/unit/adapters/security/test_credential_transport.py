"""
TransportKey and open_transport_credential()
(adapters/security/credential_crypto.py): the key as the browser sends it,
ECIES on P-256 (ECDH, HKDF-SHA256, AES-256-GCM with the kid as associated
data) over {"provider", "api_key", "iat"}.

The browser side is Node's WebCrypto (tests/unit/fixtures/crypto/
ecies_encrypt.mjs, as clients/web/src/features/models/encrypt-credential.ts
does): ecies_webcrypto.json is its committed output for a fixed test secret,
and one test runs it live (skipped where node isn't installed). The
rejections use the same scheme from Python.
"""

from __future__ import annotations

import base64
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from adapters.security.credential_crypto import (
    TransportEnvelope,
    TransportKey,
    open_transport_credential,
)
from core.credentials import TRANSPORT_MAX_AGE_SECONDS
from core.exceptions.credentials import CredentialTransportKeyError, LLMCredentialValueError
from tests.unit.fixtures.adapters.credentials import seal_for_transport

FIXTURES = Path(__file__).parents[2] / "fixtures" / "crypto"
WEBCRYPTO = json.loads((FIXTURES / "ecies_webcrypto.json").read_text())
API_KEY = "xai-0123456789abcdefWXYZ"
NOW = 1_765_000_000.0
KEY = TransportKey(app_secret=SecretStr("unit-test-app-secret-0123456789"))


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _seal(
    key: TransportKey = KEY,
    *,
    payload: Any = None,
    kid: str | None = None,
    provider: str = "xai",
    iat: float = NOW,
) -> TransportEnvelope:
    return seal_for_transport(
        key, payload=payload, kid=kid, provider=provider, api_key=API_KEY, iat=iat
    )


def _open(envelope: TransportEnvelope, *, provider: str = "xai", now: float = NOW) -> str:
    return open_transport_credential(
        KEY, envelope=envelope, provider=provider, now=now
    ).get_secret_value()


def _reason(envelope: TransportEnvelope, **kwargs: Any) -> str:
    with pytest.raises(CredentialTransportKeyError) as raised:
        _open(envelope, **kwargs)
    return raised.value.reason


def test_the_public_key_is_a_p256_jwk_with_its_kid() -> None:
    jwk = KEY.public_jwk()

    assert {k: jwk[k] for k in ("kty", "crv", "alg", "use")} == {
        "kty": "EC",
        "crv": "P-256",
        "alg": "ECDH-ES+A256GCM",
        "use": "enc",
    }
    assert jwk["kid"] == KEY.kid and len(KEY.kid) == 16
    assert "d" not in jwk


def test_the_same_secret_derives_the_same_key() -> None:
    again = TransportKey(app_secret=SecretStr("unit-test-app-secret-0123456789"))
    other = TransportKey(app_secret=SecretStr("another-app-secret-0123456789"))

    assert again.public_jwk() == KEY.public_jwk()
    assert other.kid != KEY.kid


def test_the_committed_webcrypto_payload_decrypts() -> None:
    key = TransportKey(app_secret=SecretStr(WEBCRYPTO["app_secret"]))

    opened = open_transport_credential(
        key,
        envelope=TransportEnvelope(**WEBCRYPTO["body"]),
        provider=WEBCRYPTO["provider"],
        now=WEBCRYPTO["iat"] + 1,
    )

    assert opened.get_secret_value() == WEBCRYPTO["api_key"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node isn't installed")
def test_a_live_webcrypto_payload_decrypts() -> None:
    out = subprocess.run(
        [
            "node",
            str(FIXTURES / "ecies_encrypt.mjs"),
            json.dumps(KEY.public_jwk()),
            KEY.kid,
            "xai",
            API_KEY,
            str(int(NOW)),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout

    assert _open(TransportEnvelope(**json.loads(out))) == API_KEY


def test_a_python_sealed_payload_decrypts() -> None:
    assert _open(_seal()) == API_KEY


def test_a_tampered_ciphertext_is_refused() -> None:
    envelope = _seal()
    raw = bytearray(base64.urlsafe_b64decode(envelope.ciphertext + "=="))
    raw[0] ^= 1
    tampered = TransportEnvelope(
        kid=envelope.kid, epk_jwk=envelope.epk_jwk, iv=envelope.iv, ciphertext=_b64url(bytes(raw))
    )

    assert _reason(tampered) == "undecryptable"


def test_a_key_for_another_provider_is_refused() -> None:
    assert _reason(_seal(provider="groq"), provider="xai") == "wrong_provider"


def test_an_old_or_future_iat_is_refused() -> None:
    assert _reason(_seal(iat=NOW - TRANSPORT_MAX_AGE_SECONDS - 1)) == "expired"
    assert _reason(_seal(iat=NOW + 3600)) == "expired"


def test_an_unknown_kid_is_refused() -> None:
    assert _reason(_seal(kid="0000000000000000")) == "unknown_kid"


def test_a_key_sealed_to_another_server_secret_is_refused() -> None:
    other = TransportKey(app_secret=SecretStr("another-app-secret-0123456789"))

    assert _reason(_seal(other)) == "unknown_kid"
    # Same kid claimed, other key: authentication fails.
    assert _reason(_seal(other, kid=KEY.kid)) == "undecryptable"


def test_a_point_not_on_the_curve_is_refused() -> None:
    envelope = _seal()
    bad = TransportEnvelope(
        kid=envelope.kid,
        epk_jwk={**envelope.epk_jwk, "y": _b64url(b"\x01" * 32)},
        iv=envelope.iv,
        ciphertext=envelope.ciphertext,
    )

    assert _reason(bad) == "malformed"


def test_a_malformed_payload_is_refused() -> None:
    assert _reason(_seal(payload={"provider": "xai", "api_key": API_KEY})) == "malformed"
    assert (
        _reason(_seal(payload={"provider": "xai", "api_key": API_KEY, "iat": True})) == "malformed"
    )


def test_a_value_that_cant_be_a_key_is_refused() -> None:
    with pytest.raises(LLMCredentialValueError):
        _open(_seal(payload={"provider": "xai", "api_key": "has space in it", "iat": NOW}))
