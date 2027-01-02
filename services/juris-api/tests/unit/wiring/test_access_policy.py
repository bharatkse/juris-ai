"""
The names in packages/authz's policy.yaml against the ones in this code: a
name that differs would silently deny, or never apply.
"""

from __future__ import annotations

import inspect
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from juris_authz import PolicyEngine, load_policy

from agentic.policy.agent_policy import AccessPolicyProvider, AgentPolicyNotFoundError
from agentic.tools.constants import GATED_TOOLS
from agentic.tools.messaging.email import EmailSendTool
from agentic.tools.messaging.slack import SlackPostTool
from core.constants import ADMIN_USER_ROLE, DEFAULT_USER_ROLE, READER_USER_ROLE
from core.enums import ActionTypeEnum, AgentTypeEnum
from core.request_context import bind_request_context
from wiring.cli.compare_authz import Difference, OldPolicy, compare
from wiring.factories import access_policy
from wiring.factories.registries import create_registries
from wiring.factories.tools import register_tools

POLICY = load_policy()
# Only the server runs it, on uploads: no agent may.
SERVER_ONLY_TOOLS = {"parser"}


def test_roles_agents_and_actions_exist_in_the_code() -> None:
    assert set(POLICY.roles) == {READER_USER_ROLE, DEFAULT_USER_ROLE, ADMIN_USER_ROLE}
    assert set(POLICY.agents) == {agent.value for agent in AgentTypeEnum}
    assert set(POLICY.actions) <= {action.value for action in ActionTypeEnum}


def test_tools_are_the_registered_ones() -> None:
    registries = create_registries(mcp_registry=MagicMock())
    register_tools(clients=MagicMock(), registries=registries, approval_service=MagicMock())

    registered = set(registries.tool_registry.keys())
    assert set(POLICY.tools) == registered - SERVER_ONLY_TOOLS


def test_exactly_the_tools_that_need_approval_are_sends() -> None:
    sends = {name for name, tool in POLICY.tools.items() if tool.action == "send"}
    assert sends == GATED_TOOLS


def test_every_attribute_has_a_value() -> None:
    assert set(access_policy.feature_flags()) == set(POLICY.attributes)


@pytest.mark.parametrize("messaging", [True, False])
@pytest.mark.parametrize("research", [True, False])
def test_flags_are_read_from_the_settings_each_time(messaging: bool, research: bool) -> None:
    flags = SimpleNamespace(
        ENABLE_MESSAGING_TOOLS=messaging, ENABLE_WEB_RESEARCH_FOR_LEGAL=research
    )
    with patch.object(
        access_policy, "get_settings", return_value=SimpleNamespace(agent_policy=flags)
    ):
        assert access_policy.feature_flags() == {
            "messaging_tools": messaging,
            "legal_web_research": research,
        }


@pytest.mark.parametrize("tool_class", [EmailSendTool, SlackPostTool])
def test_a_send_tool_is_mapped_to_the_name_it_calls(tool_class: type) -> None:
    (remote,) = {mapped.tool for mapped in POLICY.tools[_name(tool_class)].mcp}
    assert f'tool_name="{remote}"' in inspect.getsource(tool_class)


def _name(tool_class: type) -> str:
    return {EmailSendTool: "email_send", SlackPostTool: "slack_post"}[tool_class]


# --- AccessPolicyProvider ----------------------------------------------------


async def test_agent_policy_is_for_the_user_of_the_request() -> None:
    access = MagicMock()
    access.allowed_tools = AsyncMock(return_value=frozenset({"retriever"}))
    provider = AccessPolicyProvider(access=access)

    with bind_request_context() as context:
        context.user_id = "user-1"
        policy = await provider.get_policy(agent_id="legal")
    await provider.get_policy(agent_id="legal")

    assert policy.allowed_tools == {"retriever"}
    assert [call.kwargs["user_id"] for call in access.allowed_tools.await_args_list] == [
        "user-1",
        None,
    ]


async def test_unknown_agent_has_no_policy() -> None:
    access = MagicMock()
    access.allowed_tools = AsyncMock(return_value=None)
    with pytest.raises(AgentPolicyNotFoundError):
        await AccessPolicyProvider(access=access).get_policy(agent_id="made_up")


# --- compare_authz -----------------------------------------------------------

MESSAGING = {"email", "slack", "email_send", "slack_post"}


def _old(**changes: object) -> OldPolicy:
    return OldPolicy(
        **{
            "roles": {
                "reader": frozenset({"read", "analyze", "generate"}),
                "member": frozenset({"read", "analyze", "generate", "send"}),
                "admin": frozenset({"read", "analyze", "generate", "send", "manage_settings"}),
            },
            "agents": {
                "legal": frozenset({"retriever", "case_law_search"}),
                "contract": frozenset({"retriever", "library_lookup"}),
            },
            "settings_open_to_all": False,
            **changes,
        }
    )


OFF = {"messaging_tools": False, "legal_web_research": False}
KNOWN = frozenset({"reader", "member", "admin"})


def test_the_default_rows_give_the_same_decisions() -> None:
    differences, compared = compare(old=_old(), new=PolicyEngine(POLICY), flags=OFF, roles=KNOWN)
    assert differences == []
    # Two actions are newer than the old rows.
    assert compared == 3 * (len(ActionTypeEnum) - 2 + 2 * len(POLICY.tools))


def test_settings_that_were_open_to_all_are_reported_as_lost() -> None:
    differences, _ = compare(
        old=_old(settings_open_to_all=True), new=PolicyEngine(POLICY), flags=OFF, roles=KNOWN
    )
    assert differences == [
        Difference("member", "manage_settings", gained=False),
        Difference("reader", "manage_settings", gained=False),
    ]


def test_an_unknown_role_loses_its_research_tools() -> None:
    differences, _ = compare(
        old=_old(), new=PolicyEngine(POLICY), flags=OFF, roles=frozenset({"made_up"})
    )
    assert {d.what for d in differences} == {
        "legal agent: retriever",
        "legal agent: case_law_search",
        "contract agent: retriever",
        "contract agent: library_lookup",
    }
    assert not any(d.gained for d in differences)


def test_a_reader_may_not_be_offered_sends() -> None:
    on = {"messaging_tools": True, "legal_web_research": False}
    old = _old(
        agents={
            "legal": frozenset({"retriever", "case_law_search", *MESSAGING}),
            "contract": frozenset({"retriever", "library_lookup", *MESSAGING}),
        }
    )
    differences, _ = compare(old=old, new=PolicyEngine(POLICY), flags=on, roles=KNOWN)
    assert differences == []
