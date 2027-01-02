"""The access policy at the gateway: signed claims, both checks, and startup."""

from __future__ import annotations

import base64
import io
import json
import logging
from itertools import product
from pathlib import Path
from typing import Any

import pytest
from harness import POLICY, Gateway, running_gateway
from juris_authz import AccessRequest, Policy, PolicyEngine, load_policy
from mcp import MCPError

from mcp_gateway.api.app import create_app
from mcp_gateway.config import DEFAULT_REGISTRY_PATH, Environment, GatewaySettings
from mcp_gateway.main import configure_logging
from mcp_gateway.pipeline.authorize import Authorizer, assert_registry_matches_policy
from mcp_gateway.pipeline.context import Principal
from mcp_gateway.registry.loader import load_registry

ENGINE = PolicyEngine(load_policy())
REGISTRY = load_registry(DEFAULT_REGISTRY_PATH)


@pytest.mark.parametrize(
    "claims, visible",
    [
        ({"role": "member", "agent": "legal"}, ["lookup", "send"]),
        ({"role": "reader", "agent": "legal"}, ["lookup"]),
        ({"role": "member", "agent": "contract"}, []),
        ({"role": "no-such-role"}, []),
        ({"agent": "no-such-agent"}, []),
    ],
)
async def test_tools_are_filtered_and_checked_again_on_each_call(
    gateway: Gateway, claims: dict[str, Any], visible: list[str]
) -> None:
    async with gateway.client(**claims) as client:
        assert [tool.name for tool in (await client.list_tools()).tools] == visible

    for tool in ("lookup", "send"):
        response = await gateway.post(token=gateway.signer.token(**claims), tool=tool)
        if tool in visible:
            assert "result" in response.json(), response.text
        else:
            assert response.json()["error"]["data"] == {
                "outcome": "not_sent",
                "reason": "not_authorized",
            }
    assert [name for name, _ in gateway.upstream.calls] == visible


async def test_another_policy_version_is_refused_before_anything_runs(gateway: Gateway) -> None:
    response = await gateway.post(token=gateway.signer.token(policy_version="0" * 64))

    assert response.status_code == 409
    assert response.headers["mcp-gateway-outcome"] == "not_sent"
    assert response.headers["mcp-gateway-refused"] == "policy_version_mismatch"
    assert gateway.upstream.calls == []

    with pytest.raises((MCPError, ExceptionGroup)):
        async with gateway.client(policy_version="0" * 64) as client:
            await client.list_tools()


@pytest.mark.parametrize("claim, value", [("role", "member"), ("agent", "legal")])
async def test_a_changed_claim_breaks_the_signature(
    gateway: Gateway, claim: str, value: str
) -> None:
    token = gateway.signer.token(role="reader", agent="contract")
    header, body, signature = token.split(".")
    claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    changed = base64.urlsafe_b64encode(json.dumps({**claims, claim: value}).encode())

    response = await gateway.post(
        token=f"{header}.{changed.rstrip(b'=').decode()}.{signature}", tool="send"
    )

    assert response.status_code == 401
    assert gateway.upstream.calls == []


async def test_what_the_caller_sends_beside_the_token_is_ignored(gateway: Gateway) -> None:
    response = await gateway.post(
        token=gateway.signer.token(role="reader"),
        headers={"X-Role": "member", "Role": "member", "Agent": "legal"},
    )

    assert response.json()["error"]["data"]["reason"] == "not_authorized"
    assert gateway.upstream.calls == []


async def test_the_log_says_which_rule_decided_and_what_was_not_evaluated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = io.StringIO()
    monkeypatch.setattr("sys.stdout", output)
    configure_logging("INFO")
    try:
        async with running_gateway(tmp_path) as gateway:
            await gateway.post(token=gateway.signer.token())
            await gateway.post(token=gateway.signer.token(), tool="lookup")
            await gateway.post(token=gateway.signer.token(role="reader"))
    finally:
        logging.getLogger().handlers.clear()

    lines = [json.loads(line) for line in output.getvalue().splitlines()]
    calls = [line for line in lines if line["message"] == "mcp_tool_call"]
    assert [
        (c["role"], c["agent"], c["verdict"], c["rule"], c["not_evaluated"]) for c in calls
    ] == [
        ("member", "legal", "allowed", "legal-send", ["messaging_tools"]),
        ("member", "legal", "allowed", "legal-lookup", []),
        ("reader", "legal", "denied", None, ["messaging_tools"]),
    ]


# --- The shipped policy and registry ----------------------------------------


@pytest.mark.parametrize("role", [*ENGINE.policy.roles, "no-such-role"])
@pytest.mark.parametrize("agent", [*ENGINE.policy.agents, "no-such-agent"])
def test_the_gateway_agrees_with_the_api(role: str, agent: str) -> None:
    """
    For every registered tool and every combination of the flags: whatever the
    API allows, the gateway allows; and what only the gateway allows depends
    on a flag it reports as not evaluated.
    """

    authorizer = Authorizer(
        environment=Environment.DEVELOPMENT,
        engine=ENGINE,
        enabled_servers=frozenset(server.name for server in REGISTRY.servers()),
    )
    principal = Principal(user_id="u", role=role, agent=agent, issuer="i", token_id="t")
    flags = [name for name, a in ENGINE.policy.attributes.items() if a.api_only]
    assert set(flags) == set(ENGINE.policy.attributes), "a new attribute the gateway must send"

    for server in REGISTRY.servers():
        for tool in server.tools:
            gateway = authorizer.authorize(principal=principal, server=server, tool=tool)
            name = ENGINE.policy.mcp_tools[server.name, tool.name]
            for values in product([False, True], repeat=len(flags)):
                attributes = dict(zip(flags, values, strict=True))
                api = ENGINE.decide(
                    AccessRequest(
                        role=role,
                        action=ENGINE.policy.tools[name].action,
                        agent=agent,
                        tool=name,
                        attributes=attributes,
                    )
                )
                if api.allowed:
                    assert gateway.allowed, (tool.name, attributes)
                elif gateway.allowed:
                    assert any(not attributes[flag] for flag in gateway.unevaluated)


def test_the_shipped_registry_and_policy_agree() -> None:
    assert_registry_matches_policy(registry=REGISTRY, engine=ENGINE)


def _changed_policy(change: Any) -> PolicyEngine:
    content = ENGINE.policy.model_dump(mode="json")
    change(content)
    return PolicyEngine(Policy.model_validate(content))


@pytest.mark.parametrize(
    "change, problem",
    [
        (lambda p: p["tools"]["email_send"].update(mcp=[]), "only in the registry"),
        (
            lambda p: p["tools"]["case_law_search"].update(
                mcp=[{"server": "gmail", "tool": "search"}]
            ),
            "only in the access policy",
        ),
        (lambda p: p["tools"]["email_send"].update(action="read"), "reads in one"),
    ],
)
def test_a_disagreement_stops_the_start(change: Any, problem: str) -> None:
    with pytest.raises(ValueError, match=problem):
        assert_registry_matches_policy(registry=REGISTRY, engine=_changed_policy(change))


def test_the_app_does_not_start_when_they_disagree() -> None:
    settings = GatewaySettings(
        ENVIRONMENT=Environment.TESTING,
        JWKS_URL="http://jwks/jwks.json",  # type: ignore[arg-type]
        EGRESS_ALLOWLIST=frozenset({"http://sandbox-mcp:8765"}),
    )

    with pytest.raises(ValueError, match="disagree"):
        create_app(settings, policy=POLICY)
