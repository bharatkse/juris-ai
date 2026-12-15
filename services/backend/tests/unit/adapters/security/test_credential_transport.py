"""
TransportKeyring and open_transport_credential()
(adapters/security/credential_crypto.py): the key as the admin UI sends it,
RSA-OAEP (SHA-256) over {"provider", "api_key", "iat"}.

The browser round trip runs Node's WebCrypto against the JWK the server
serves, exactly as clients/web/src/lib/crypto/encrypt-credential.ts does;
skipped where node isn't installed. No private key is committed: each run
generates its own.
"""

from __future__ import annotations

import base64
import json
import shutil
import subprocess
import time
from functools import cache
from typing import Any

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from adapters.security.credential_crypto import (
    TransportKeyring,
    open_transport_credential,
)
from core.credentials import TRANSPORT_MAX_AGE_SECONDS
from core.exceptions.credentials import CredentialTransportKeyError, LLMCredentialValueError

API_KEY = "xai-0123456789abcdefWXYZ"
NOW = 1_765_000_000.0


@cache
def _pem(bits: int = 3072, name: str = "current") -> str:
    """A fresh private key per (bits, name), generated once per run."""

    key = rsa.generate_private_key(public_exponent=65537, key_size=bits)
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()


def _keyring() -> TransportKeyring:
    return TransportKeyring(keys={"t2": _pem(), "t1": _pem(name="previous")}, current_kid="t2")


def _seal(keyring: TransportKeyring, payload: Any, *, kid: str = "t2") -> str:
    """Encrypt as the browser does, with the public half of ``kid``."""

    public = keyring._keys[kid].public_key()
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    ciphertext = public.encrypt(
        data,
        padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None),
    )
    return base64.b64encode(ciphertext).decode()


def _open(
    keyring: TransportKeyring, ciphertext_b64: str, *, kid: str = "t2", provider: str = "xai"
):
    return open_transport_credential(
        keyring, kid=kid, ciphertext_b64=ciphertext_b64, provider=provider, now=NOW
    )


def _payload(**overrides: Any) -> dict[str, Any]:
    return {"provider": "xai", "api_key": API_KEY, "iat": int(NOW)} | overrides


def _reason(exc: pytest.ExceptionInfo[CredentialTransportKeyError]) -> str:
    return exc.value.reason


def test_a_sealed_payload_opens_to_the_key() -> None:
    keyring = _keyring()
    assert _open(keyring, _seal(keyring, _payload())).get_secret_value() == API_KEY


def test_the_previous_kid_is_still_accepted() -> None:
    keyring = _keyring()
    sealed = _seal(keyring, _payload(), kid="t1")
    assert _open(keyring, sealed, kid="t1").get_secret_value() == API_KEY


def test_an_unknown_kid_is_refused() -> None:
    keyring = _keyring()
    with pytest.raises(CredentialTransportKeyError) as exc:
        _open(keyring, _seal(keyring, _payload()), kid="t0")
    assert _reason(exc) == "unknown_kid"


def test_a_ciphertext_for_another_kid_does_not_decrypt() -> None:
    keyring = _keyring()
    with pytest.raises(CredentialTransportKeyError) as exc:
        _open(keyring, _seal(keyring, _payload(), kid="t1"), kid="t2")
    assert _reason(exc) == "undecryptable"


def test_a_tampered_ciphertext_does_not_decrypt() -> None:
    keyring = _keyring()
    raw = bytearray(base64.b64decode(_seal(keyring, _payload())))
    raw[10] ^= 0x01
    with pytest.raises(CredentialTransportKeyError) as exc:
        _open(keyring, base64.b64encode(bytes(raw)).decode())
    assert _reason(exc) == "undecryptable"


def test_a_payload_for_another_provider_is_refused() -> None:
    keyring = _keyring()
    sealed = _seal(keyring, _payload(provider="groq"))
    with pytest.raises(CredentialTransportKeyError) as exc:
        _open(keyring, sealed, provider="xai")
    assert _reason(exc) == "wrong_provider"


@pytest.mark.parametrize(
    "iat", [NOW - TRANSPORT_MAX_AGE_SECONDS - 1, NOW + 3600], ids=["too-old", "future"]
)
def test_a_payload_outside_its_time_limit_is_refused(iat: float) -> None:
    keyring = _keyring()
    with pytest.raises(CredentialTransportKeyError) as exc:
        _open(keyring, _seal(keyring, _payload(iat=int(iat))))
    assert _reason(exc) == "expired"


def test_a_payload_within_its_time_limit_opens() -> None:
    keyring = _keyring()
    sealed = _seal(keyring, _payload(iat=int(NOW - TRANSPORT_MAX_AGE_SECONDS + 5)))
    assert _open(keyring, sealed).get_secret_value() == API_KEY


@pytest.mark.parametrize(
    "payload",
    [
        b"not json",
        b'"a string"',
        {"provider": "xai", "api_key": API_KEY},
        {"provider": "xai", "api_key": API_KEY, "iat": "now"},
        {"provider": "xai", "api_key": API_KEY, "iat": True},
        {"provider": "xai", "api_key": API_KEY, "iat": int(NOW), "extra": 1},
    ],
    ids=["not-json", "not-object", "no-iat", "iat-text", "iat-bool", "extra-field"],
)
def test_a_malformed_payload_is_refused(payload: Any) -> None:
    keyring = _keyring()
    with pytest.raises(CredentialTransportKeyError) as exc:
        _open(keyring, _seal(keyring, payload))
    assert _reason(exc) == "malformed"


def test_text_that_is_not_base64_is_refused() -> None:
    with pytest.raises(CredentialTransportKeyError) as exc:
        _open(_keyring(), "not base64!")
    assert _reason(exc) == "malformed"


@pytest.mark.parametrize(
    "api_key", ["short", "has a space in it", "x" * 257, "tab\tkey-0123456789", 12345678]
)
def test_a_value_that_cannot_be_a_key_is_refused(api_key: Any) -> None:
    keyring = _keyring()
    with pytest.raises(LLMCredentialValueError):
        _open(keyring, _seal(keyring, _payload(api_key=api_key)))


def test_a_key_under_3072_bits_is_refused_at_load() -> None:
    with pytest.raises(ValueError, match="at least 3072 bits"):
        TransportKeyring(keys={"t1": _pem(2048)}, current_kid="t1")


def test_a_key_that_is_not_pem_is_refused_without_echoing_it() -> None:
    with pytest.raises(ValueError) as exc:
        TransportKeyring(keys={"t1": "secret-not-a-pem"}, current_kid="t1")
    assert "secret-not-a-pem" not in str(exc.value)


def test_the_jwk_is_the_current_public_key_and_nothing_private() -> None:
    keyring = _keyring()
    jwk = keyring.public_jwk()
    assert set(jwk) == {"kty", "kid", "alg", "use", "key_ops", "n", "e"}
    assert jwk["kid"] == "t2"
    assert jwk["alg"] == "RSA-OAEP-256"
    numbers = keyring._keys["t2"].public_key().public_numbers()
    n = int.from_bytes(base64.urlsafe_b64decode(jwk["n"] + "=" * (-len(jwk["n"]) % 4)), "big")
    assert n == numbers.n
    assert "PRIVATE" not in repr(keyring)


_NODE_ENCRYPT = """
const [jwk, payload] = [JSON.parse(process.argv[1]), process.argv[2]];
const key = await crypto.subtle.importKey(
  "jwk", jwk, { name: "RSA-OAEP", hash: "SHA-256" }, false, ["encrypt"]);
const sealed = await crypto.subtle.encrypt(
  { name: "RSA-OAEP" }, key, new TextEncoder().encode(payload));
process.stdout.write(Buffer.from(sealed).toString("base64"));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node (WebCrypto)")
def test_a_payload_sealed_by_webcrypto_with_the_served_jwk_opens() -> None:
    keyring = _keyring()
    payload = json.dumps({"provider": "groq", "api_key": API_KEY, "iat": int(time.time())})
    result = subprocess.run(
        [
            "node",
            "--input-type=module",
            "-e",
            _NODE_ENCRYPT,
            json.dumps(keyring.public_jwk()),
            payload,
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    opened = open_transport_credential(
        keyring, kid="t2", ciphertext_b64=result.stdout, provider="groq", now=time.time()
    )
    assert opened.get_secret_value() == API_KEY
