"""Tokens for the MCP gateway, and the keys published for them."""

from __future__ import annotations

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from adapters.security.gateway_token import ApprovalClaim, GatewayTokenIssuer


def _key() -> ec.EllipticCurvePrivateKey:
    return ec.generate_private_key(ec.SECP256R1())


CLAIMS = {"user_id": "user-1", "role": "member", "agent": "legal", "policy_version": "v1"}


def _issuer(**changes) -> GatewayTokenIssuer:
    return GatewayTokenIssuer(
        **{"signing_key": _key(), "issuer": "juris-api", "ttl_s": 60, **changes}
    )


def _decode(token: str, jwks: dict) -> dict:
    kid = jwt.get_unverified_header(token)["kid"]
    (jwk,) = (key for key in jwks["keys"] if key["kid"] == kid)
    return jwt.decode(
        token,
        jwt.PyJWK(jwk).key,
        algorithms=["ES256"],
        audience="mcp-gateway",
        issuer="juris-api",
    )


def test_token_verifies_against_the_published_key() -> None:
    issuer = _issuer()
    token = issuer.issue(**CLAIMS)

    header = jwt.get_unverified_header(token)
    claims = _decode(token, issuer.jwks())

    assert header["alg"] == "ES256"
    assert (claims["sub"], claims["role"], claims["agent"], claims["policy_version"]) == (
        "user-1",
        "member",
        "legal",
        "v1",
    )
    assert claims["exp"] - claims["iat"] == 60


def test_an_approval_is_signed_into_the_token() -> None:
    issuer = _issuer()
    parts = {"id": "appr_1", "server": "mail", "tool": "send", "arguments_hash": "abc"}

    token = issuer.issue(**CLAIMS, approval=ApprovalClaim(**parts))

    assert _decode(token, issuer.jwks())["approval"] == parts
    assert "approval" not in _decode(issuer.issue(**CLAIMS), issuer.jwks())
    for name in parts:
        with pytest.raises(ValueError, match="approval"):
            issuer.issue(**CLAIMS, approval=ApprovalClaim(**{**parts, name: ""}))


def test_every_token_has_its_own_id() -> None:
    issuer = _issuer()
    ids = {_decode(issuer.issue(**CLAIMS), issuer.jwks())["jti"] for _ in range(5)}
    assert len(ids) == 5


@pytest.mark.parametrize("ttl_s", [0, 301])
def test_lifetime_is_at_most_five_minutes(ttl_s: int) -> None:
    with pytest.raises(ValueError):
        _issuer(ttl_s=ttl_s)


@pytest.mark.parametrize("missing", CLAIMS)
def test_no_token_with_an_empty_claim(missing: str) -> None:
    with pytest.raises(ValueError):
        _issuer().issue(**{**CLAIMS, missing: ""})


def test_rotation_publishes_both_keys_and_signs_with_the_first() -> None:
    old, new = _key(), _key()
    before = _issuer(signing_key=old, secondary_key=new)
    after = _issuer(signing_key=new, secondary_key=old)

    assert len(before.jwks()["keys"]) == 2
    # Tokens of either stage verify against the keys of the other.
    assert _decode(before.issue(**CLAIMS), after.jwks())["sub"] == "user-1"
    assert _decode(after.issue(**CLAIMS), before.jwks())["sub"] == "user-1"


def test_only_public_parts_are_published() -> None:
    issuer = _issuer(secondary_key=_key())
    for key in issuer.jwks()["keys"]:
        assert set(key) == {"kty", "crv", "x", "y", "kid", "use", "alg"}


@pytest.mark.parametrize("purpose", ["audit", "switches"])
def test_an_administrators_token_has_one_purpose_and_names_no_agent(purpose: str) -> None:
    issuer = _issuer()
    issue = getattr(issuer, f"issue_for_{purpose}")
    token = issue(user_id="admin-1", role="admin", policy_version="v1")

    with pytest.raises(jwt.InvalidAudienceError):
        _decode(token, issuer.jwks())
    claims = jwt.decode(token, options={"verify_signature": False})
    assert claims["aud"] == f"mcp-gateway-{purpose}"
    assert "agent" not in claims
    assert (claims["sub"], claims["role"], claims["policy_version"]) == ("admin-1", "admin", "v1")
    assert claims["exp"] - claims["iat"] == 60


@pytest.mark.parametrize("purpose", ["audit", "switches"])
@pytest.mark.parametrize("missing", ["user_id", "role", "policy_version"])
def test_an_administrators_token_needs_a_user_with_a_role(missing: str, purpose: str) -> None:
    claims = {"user_id": "admin-1", "role": "admin", "policy_version": "v1", missing: ""}
    with pytest.raises(ValueError):
        getattr(_issuer(), f"issue_for_{purpose}")(**claims)
