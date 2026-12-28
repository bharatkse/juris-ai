"""Tokens for the MCP gateway, and the keys published for them."""

from __future__ import annotations

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from adapters.security.gateway_token import GatewayTokenIssuer


def _key() -> ec.EllipticCurvePrivateKey:
    return ec.generate_private_key(ec.SECP256R1())


def _issuer(**changes) -> GatewayTokenIssuer:
    return GatewayTokenIssuer(
        **{"signing_key": _key(), "issuer": "juris-api", "ttl_s": 60, **changes}
    )


def _decode(token: str, jwks: dict) -> dict:
    kid = jwt.get_unverified_header(token)["kid"]
    (jwk,) = [key for key in jwks["keys"] if key["kid"] == kid]
    return jwt.decode(
        token,
        jwt.PyJWK(jwk).key,
        algorithms=["ES256"],
        audience="mcp-gateway",
        issuer="juris-api",
    )


def test_token_verifies_against_the_published_key() -> None:
    issuer = _issuer()
    token = issuer.issue(user_id="user-1")

    header = jwt.get_unverified_header(token)
    claims = _decode(token, issuer.jwks())

    assert header["alg"] == "ES256"
    assert claims["sub"] == "user-1"
    assert claims["exp"] - claims["iat"] == 60


def test_every_token_has_its_own_id() -> None:
    issuer = _issuer()
    ids = {_decode(issuer.issue(user_id="u"), issuer.jwks())["jti"] for _ in range(5)}
    assert len(ids) == 5


@pytest.mark.parametrize("ttl_s", [0, 301])
def test_lifetime_is_at_most_five_minutes(ttl_s: int) -> None:
    with pytest.raises(ValueError):
        _issuer(ttl_s=ttl_s)


def test_no_token_without_a_user() -> None:
    with pytest.raises(ValueError):
        _issuer().issue(user_id="")


def test_rotation_publishes_both_keys_and_signs_with_the_first() -> None:
    old, new = _key(), _key()
    before = _issuer(signing_key=old, secondary_key=new)
    after = _issuer(signing_key=new, secondary_key=old)

    assert len(before.jwks()["keys"]) == 2
    # Tokens of either stage verify against the keys of the other.
    assert _decode(before.issue(user_id="u"), after.jwks())["sub"] == "u"
    assert _decode(after.issue(user_id="u"), before.jwks())["sub"] == "u"


def test_only_public_parts_are_published() -> None:
    issuer = _issuer(secondary_key=_key())
    for key in issuer.jwks()["keys"]:
        assert set(key) == {"kty", "crv", "x", "y", "kid", "use", "alg"}
