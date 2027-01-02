"""What refuses to load, and what changes the version."""

from __future__ import annotations

from importlib.resources import files
from pathlib import Path

import pytest

from juris_authz import PolicyError, load_policy, parse_policy

TEXT = files("juris_authz").joinpath("policy.yaml").read_text(encoding="utf-8")


def _with(old: str, new: str) -> str:
    assert TEXT.count(old) >= 1, old
    return TEXT.replace(old, new, 1)


@pytest.mark.parametrize(
    "text, message",
    [
        pytest.param(_with("id: legal-tools", "id: research"), "duplicate", id="rule ID twice"),
        pytest.param(_with("  web_research: {", "  retriever: {"), "given twice", id="tool twice"),
        pytest.param(_with("agents: [legal, contract]", "agents: [legal, legal]"), "duplicate", id="agent twice"),
        pytest.param(_with("    effect: allow", "    effect: allow\n    note: x"), "note", id="unknown rule field"),
        pytest.param(_with("schema_version: 1", "schema_version: 1\nextra: 1"), "extra", id="unknown field"),
        pytest.param(_with("{ action: read }", "{ action: read, gated: true }"), "gated", id="unknown tool field"),
        pytest.param(_with("roles: [admin]", "roles: [root]"), "unknown roles", id="unknown role"),
        pytest.param(_with("agents: [legal]\n", "agents: [lawyer]\n"), "unknown agents", id="unknown agent"),
        pytest.param(_with("tools: [web_research]", "tools: [web]"), "unknown tools", id="unknown tool"),
        pytest.param(_with("actions: [send]", "actions: [post]"), "unknown actions", id="unknown action"),
        pytest.param(_with("{ action: read }", "{ action: look }"), "unknown actions", id="unknown tool action"),
        pytest.param(_with("when: { legal_web_research: true }", "when: { web: true }"), "unknown attributes", id="unknown attribute"),
        pytest.param(_with("when: { legal_web_research: true }", "when: { legal_web_research: 1 }"), "legal_web_research", id="condition not a boolean"),
        pytest.param(_with("effect: allow", "effect: permit"), "effect", id="unknown effect"),
        pytest.param(_with("messaging_tools: { api_only: true }", "messaging_tools: {}"), "api_only", id="api_only not stated"),
        pytest.param(_with("    actions: [send]", "    actions: [send]\n    tools: [email_send]"), "needs either", id="both kinds in one rule"),
        pytest.param(_with("tool: chat_postMessage", "tool: send_message"), "duplicate", id="MCP tool twice"),
        pytest.param(_with("schema_version: 1", "schema_version: 2"), "schema_version", id="other schema"),
        pytest.param("", "invalid", id="empty file"),
        pytest.param("roles: [", "invalid", id="not YAML"),
    ],
)  # fmt: skip
def test_refuses_to_load(text: str, message: str) -> None:
    with pytest.raises(PolicyError, match=message):
        parse_policy(text)


def test_loads_from_a_path(tmp_path: Path) -> None:
    path = tmp_path / "policy.yaml"
    path.write_text(TEXT)

    assert load_policy(path) == load_policy()


def test_the_version_follows_the_content_only() -> None:
    version = load_policy().version

    assert parse_policy("# a comment\n" + TEXT).version == version
    # An api_only condition counts too, though the gateway doesn't evaluate it.
    for old, new in [
        ("when: { messaging_tools: true }", "when: { messaging_tools: false }"),
        ("roles: [member, admin]", "roles: [admin]"),
        ("legal_web_research: { api_only: true }", "legal_web_research: { api_only: false }"),
    ]:
        assert parse_policy(_with(old, new)).version != version


def test_the_versions_of_two_loads_agree() -> None:
    assert load_policy().version == load_policy().version
    assert len(load_policy().version) == 64
