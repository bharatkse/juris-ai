"""
What policy.yaml may contain. Anything else refuses to load: an unknown
field, a name that isn't declared, a rule ID used twice.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from enum import StrEnum
from functools import cached_property
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator


class PolicyError(ValueError):
    """The policy can't be used."""


class Effect(StrEnum):
    ALLOW = "allow"
    DENY = "deny"


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Attribute(_Model):
    # Required, so nobody adds one without deciding who can evaluate it.
    api_only: StrictBool


class McpTool(_Model):
    server: str = Field(min_length=1)
    tool: str = Field(min_length=1)


class PolicyTool(_Model):
    action: str
    mcp: tuple[McpTool, ...] = ()


class Rule(_Model):
    """
    Either about users (``roles`` and ``actions``) or about tools (``agents``
    and ``tools``, optionally narrowed to ``roles``).
    """

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    effect: Effect
    roles: tuple[str, ...] = ()
    actions: tuple[str, ...] = ()
    agents: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()
    when: Mapping[str, StrictBool] = Field(default_factory=dict)

    @property
    def about_tools(self) -> bool:
        return bool(self.tools)

    @model_validator(mode="after")
    def _one_kind(self) -> Self:
        about_user = bool(self.roles and self.actions) and not (self.agents or self.tools)
        about_tools = bool(self.agents and self.tools) and not self.actions
        if about_user == about_tools:
            raise ValueError(
                f"rule '{self.id}' needs either roles and actions, or agents and tools"
            )
        return self


class Policy(_Model):
    schema_version: Literal[1]
    roles: tuple[str, ...] = Field(min_length=1)
    agents: tuple[str, ...] = Field(min_length=1)
    actions: tuple[str, ...] = Field(min_length=1)
    attributes: Mapping[str, Attribute] = Field(default_factory=dict)
    tools: Mapping[str, PolicyTool]
    rules: tuple[Rule, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        for name in ("roles", "agents", "actions"):
            _no_duplicates(name, getattr(self, name))
        _no_duplicates("rule IDs", (rule.id for rule in self.rules))
        _no_duplicates(
            "MCP tools",
            (f"{mcp.server}/{mcp.tool}" for tool in self.tools.values() for mcp in tool.mcp),
        )

        for name, tool in self.tools.items():
            _all_known(f"tool '{name}'", "actions", [tool.action], self.actions)
        for rule in self.rules:
            where = f"rule '{rule.id}'"
            for kind in ("roles", "agents", "actions", "tools"):
                _no_duplicates(f"{kind} of {where}", getattr(rule, kind))
                _all_known(where, kind, getattr(rule, kind), getattr(self, kind))
            _all_known(where, "attributes", rule.when, self.attributes)
        return self

    @cached_property
    def version(self) -> str:
        """A hash of the content. Comments and layout don't change it."""

        content = json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(content.encode()).hexdigest()

    @cached_property
    def mcp_tools(self) -> Mapping[tuple[str, str], str]:
        """(server, its tool name) -> our tool name."""

        return {
            (mcp.server, mcp.tool): name for name, tool in self.tools.items() for mcp in tool.mcp
        }


def _no_duplicates(what: str, names: Iterable[str]) -> None:
    seen: set[str] = set()
    for name in names:
        if name in seen:
            raise ValueError(f"duplicate in {what}: '{name}'")
        seen.add(name)


def _all_known(where: str, kind: str, names: Iterable[str], known: Iterable[str]) -> None:
    if unknown := sorted(set(names) - set(known)):
        raise ValueError(f"{where} names unknown {kind}: {', '.join(unknown)}")
