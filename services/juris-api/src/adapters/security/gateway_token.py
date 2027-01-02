"""
Tokens for the MCP gateway.

Short-lived ES256 JWTs that say who a tool call is for: the user, their role,
the agent acting for them, the version of the access policy (packages/authz)
the API decided with and, for a call that sends something, the user's approval.
The gateway checks them against the public keys served by /api/v1/.well-known/jwks.json.
Separate from the users' own access tokens (jwt.py), which stay HS256 and are
never sent to the gateway.
"""

from __future__ import annotations

import base64
import hashlib
import json
import time
from dataclasses import asdict, dataclass
from typing import Any
from uuid import uuid4

import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from jwt.algorithms import ECAlgorithm

ALGORITHM = "ES256"
AUDIENCE = "mcp-gateway"
# For an administrator's request to the gateway's audit, or its send switches.
# No kind of token works for another.
AUDIT_AUDIENCE = "mcp-gateway-audit"
SWITCHES_AUDIENCE = "mcp-gateway-switches"
# For a user's request about their own Gmail connection and Google's questions.
CONNECTIONS_AUDIENCE = "mcp-gateway-connections"
MAX_TTL_S = 300


@dataclass(frozen=True, slots=True)
class ApprovalClaim:
    """
    What the user approved: one call, by the gateway's name of its server, the
    tool and juris_crypto.arguments_hash(). The gateway accepts it once.
    """

    id: str
    server: str
    tool: str
    arguments_hash: str
    # The user's own account it is sent from, where there is one.
    connection: str | None = None
    account: str | None = None

    def claims(self) -> dict[str, str]:
        """Raises ValueError if it is incomplete."""

        required = (self.id, self.server, self.tool, self.arguments_hash)
        if not all(required) or bool(self.connection) != bool(self.account):
            raise ValueError("An approval names its ID, server, tool and arguments.")
        return {name: value for name, value in asdict(self).items() if value}


def _public_jwk(key: ec.EllipticCurvePrivateKey) -> dict[str, Any]:
    """The public half as a JWK; its kid is the RFC 7638 thumbprint."""

    public: dict[str, Any] = ECAlgorithm.to_jwk(key.public_key(), as_dict=True)
    required = {name: public[name] for name in ("crv", "kty", "x", "y")}
    digest = hashlib.sha256(
        json.dumps(required, sort_keys=True, separators=(",", ":")).encode()
    ).digest()
    kid = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return {**required, "kid": kid, "use": "sig", "alg": ALGORITHM}


class GatewayTokenIssuer:
    """
    Signs with ``signing_key``; publishes it and ``secondary_key``.

    To rotate: publish the new key as secondary, swap the two once the
    gateway has it, then remove the old one after the last token expired.
    """

    def __init__(
        self,
        *,
        signing_key: ec.EllipticCurvePrivateKey,
        secondary_key: ec.EllipticCurvePrivateKey | None = None,
        issuer: str,
        ttl_s: int,
    ) -> None:
        if not 0 < ttl_s <= MAX_TTL_S:
            raise ValueError(f"Gateway tokens live at most {MAX_TTL_S} seconds.")
        self._signing_key = signing_key
        self._issuer = issuer
        self._ttl_s = ttl_s
        self._keys = [_public_jwk(key) for key in (signing_key, secondary_key) if key is not None]

    def issue(
        self,
        *,
        user_id: str,
        role: str,
        agent: str,
        policy_version: str,
        approval: ApprovalClaim | None = None,
    ) -> str:
        """A new token, with its own id, for one call."""

        if not (user_id and role and agent and policy_version):
            raise ValueError("A gateway token needs a user, role, agent and policy version.")
        return self._sign(
            aud=AUDIENCE,
            sub=user_id,
            role=role,
            agent=agent,
            policy_version=policy_version,
            **({"approval": approval.claims()} if approval is not None else {}),
        )

    def issue_for_audit(self, *, user_id: str, role: str, policy_version: str) -> str:
        """For one request of a person to the gateway's audit."""

        return self._for_a_person(AUDIT_AUDIENCE, user_id, role, policy_version)

    def issue_for_switches(self, *, user_id: str, role: str, policy_version: str) -> str:
        """For one request of a person to the gateway's send switches."""

        return self._for_a_person(SWITCHES_AUDIENCE, user_id, role, policy_version)

    def issue_for_connections(self, *, user_id: str, role: str, policy_version: str) -> str:
        """For one request of a user about their own connection."""

        return self._for_a_person(CONNECTIONS_AUDIENCE, user_id, role, policy_version)

    def _for_a_person(self, audience: str, user_id: str, role: str, policy_version: str) -> str:
        if not (user_id and role and policy_version):
            raise ValueError("A person's token needs a user, role and policy version.")
        return self._sign(aud=audience, sub=user_id, role=role, policy_version=policy_version)

    def _sign(self, **claims: Any) -> str:
        now = int(time.time())
        return jwt.encode(
            {
                "iss": self._issuer,
                **claims,
                "iat": now,
                "exp": now + self._ttl_s,
                "jti": str(uuid4()),
            },
            self._signing_key,
            algorithm=ALGORITHM,
            headers={"kid": self._keys[0]["kid"]},
        )

    def jwks(self) -> dict[str, Any]:
        """The public keys, as a JWK Set (RFC 7517)."""

        return {"keys": [dict(key) for key in self._keys]}
