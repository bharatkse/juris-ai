"""Tokens, the 401 answer and the metadata it points to."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import httpx2
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from harness import POLICY, Gateway, JwksServer, Signer, running_gateway

from mcp_gateway.pipeline.authenticate import JwksCache, JwksUnavailableError

METADATA_URL = (
    "https://gateway.example/.well-known/oauth-protected-resource/servers/test-server/mcp"
)


def _invalid_tokens(signer: Signer) -> dict[str, str | None]:
    now = int(time.time())
    public_pem = signer.key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    # Hand-made: PyJWT refuses to use a public key as an HMAC secret.
    import base64
    import hashlib
    import hmac
    import json

    def b64(data: bytes) -> bytes:
        return base64.urlsafe_b64encode(data).rstrip(b"=")

    signed = b".".join(
        b64(json.dumps(part).encode())
        for part in ({"alg": "HS256", "kid": signer.kid}, signer.claims())
    )
    confused = signed + b"." + b64(hmac.new(public_pem, signed, hashlib.sha256).digest())

    return {
        "missing": None,
        "garbage": "not-a-token",
        "expired": signer.token(iat=now - 120, exp=now - 60),
        "wrong_audience": signer.token(aud="juris-api"),
        "wrong_issuer": signer.token(iss="someone-else"),
        "algorithm_none": jwt.encode(
            signer.claims(), "", algorithm="none", headers={"kid": signer.kid}
        ),
        "algorithm_hs256_with_public_key": confused.decode(),
        "other_key_same_kid": Signer(kid=signer.kid).token(),
        "unknown_kid": Signer().token(),
        "no_kid": jwt.encode(signer.claims(), signer.key, algorithm="ES256"),
        "no_subject": signer.token(sub=None),
        "empty_subject": signer.token(sub=""),
        "no_token_id": signer.token(jti=None),
        "no_issued_at": signer.token(iat=None),
        "no_role": signer.token(role=None),
        "empty_role": signer.token(role=""),
        "role_not_text": signer.token(role=["member"]),
        "no_agent": signer.token(agent=None),
        "no_policy_version": signer.token(policy_version=None),
        "longer_than_five_minutes": signer.token(iat=now, exp=now + 301),
    }


@pytest.mark.parametrize("case", sorted(_invalid_tokens(Signer())))
async def test_invalid_token_is_401_and_points_to_the_metadata(gateway: Gateway, case: str) -> None:
    response = await gateway.post(token=_invalid_tokens(gateway.signer)[case])

    assert response.status_code == 401
    assert f'resource_metadata="{METADATA_URL}"' in response.headers["www-authenticate"]
    assert response.headers["mcp-gateway-refused"] == "unauthenticated"
    assert gateway.upstream.calls == []


async def test_valid_token_is_accepted(gateway: Gateway) -> None:
    response = await gateway.post(token=gateway.signer.token())

    assert response.status_code == 200
    assert gateway.upstream.calls == [("send", {"text": "hello"})]


async def test_metadata_is_public_and_does_not_offer_oauth(gateway: Gateway) -> None:
    async with httpx2.AsyncClient(base_url=gateway.origin) as client:
        path = METADATA_URL.removeprefix("https://gateway.example")
        response = await client.get(path)
        unknown = await client.get(path.replace("test-server", "other"))

    assert response.status_code == 200
    body = response.json()
    assert body["resource"] == "https://gateway.example/servers/test-server/mcp"
    assert body["juris_sandbox"] is True
    assert body["juris_policy_version"] == POLICY.version
    assert "authorization_servers" not in body
    assert unknown.status_code == 404


async def test_two_keys_are_active_during_rotation(gateway: Gateway) -> None:
    new = Signer()
    gateway.jwks.signers.append(new)

    assert (await gateway.post(token=gateway.signer.token())).status_code == 200
    assert (await gateway.post(token=new.token())).status_code == 200


async def test_jwks_down_and_nothing_cached_is_503(gateway: Gateway) -> None:
    gateway.jwks.up = False

    response = await gateway.post(token=gateway.signer.token())

    assert response.status_code == 503
    assert response.headers["mcp-gateway-refused"] == "keys_unavailable"
    assert gateway.upstream.calls == []


# --- The key cache, on a fake clock -----------------------------------------


class _Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> _Clock:
    return _Clock()


@pytest.fixture
def server() -> JwksServer:
    return JwksServer(signers=[Signer(kid="a")])


@pytest.fixture
def cache(clock: _Clock, server: JwksServer) -> JwksCache:
    return JwksCache(
        url="http://jwks/jwks.json",
        http_client=httpx2.AsyncClient(transport=httpx2.ASGITransport(app=server.app())),
        ttl_s=300,
        max_stale_s=900,
        min_refetch_s=30,
        clock=clock,
    )


async def test_keys_are_cached(cache: JwksCache, server: JwksServer) -> None:
    for _ in range(5):
        assert await cache.key("a") is not None
    assert server.fetches == 1


async def test_unknown_kid_refetches_at_most_once_per_interval(
    cache: JwksCache, server: JwksServer, clock: _Clock
) -> None:
    await cache.key("a")
    for number in range(20):
        assert await cache.key(f"made-up-{number}") is None
    assert server.fetches == 1

    clock.now += 31
    server.signers.append(Signer(kid="b"))
    assert await cache.key("b") is not None
    for number in range(20):
        assert await cache.key(f"made-up-{number}") is None
    assert server.fetches == 2


async def test_cached_key_outlives_an_outage_for_a_limited_time(
    cache: JwksCache, server: JwksServer, clock: _Clock
) -> None:
    await cache.key("a")
    server.up = False

    clock.now += 600
    assert await cache.key("a") is not None

    clock.now += 301
    with pytest.raises(JwksUnavailableError):
        await cache.key("a")


async def test_withdrawn_key_stops_working(
    cache: JwksCache, server: JwksServer, clock: _Clock
) -> None:
    await cache.key("a")
    server.signers[:] = [Signer(kid="b")]
    clock.now += 301
    assert await cache.key("a") is None


async def test_failed_fetches_are_spaced_out(cache: JwksCache, server: JwksServer) -> None:
    server.up = False
    for _ in range(10):
        with pytest.raises(JwksUnavailableError):
            await cache.key("a")
    assert server.fetches == 1


async def test_only_p256_signing_keys_are_used(cache: JwksCache, server: JwksServer) -> None:
    good = server.signers[0].jwk()

    class Odd(Signer):
        def __init__(self, **changes: Any) -> None:
            super().__init__()
            self._changes = changes

        def jwk(self) -> dict[str, Any]:
            return {**good, **self._changes}

    server.signers[:] = [
        Odd(kid="enc", use="enc"),
        Odd(kid="other-alg", alg="ES384"),
        Odd(kid="symmetric", kty="oct", k="c2VjcmV0"),
    ]
    for kid in ("enc", "other-alg", "symmetric"):
        assert await cache.key(kid) is None


async def test_gateway_answers_401_not_503_for_a_made_up_kid(tmp_path: Path) -> None:
    async with running_gateway(tmp_path) as gateway:
        assert (await gateway.post(token=gateway.signer.token())).status_code == 200
        assert (await gateway.post(token=Signer().token())).status_code == 401
        assert gateway.jwks.fetches == 1
