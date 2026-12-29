"""Reads policy.yaml."""

from __future__ import annotations

from importlib.resources import files
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from juris_authz.models import Policy, PolicyError


class _StrictLoader(yaml.SafeLoader):
    """SafeLoader that refuses a key given twice, where YAML keeps the last."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        keys = [self.construct_object(key, deep=True) for key, _ in node.value]
        if duplicates := {str(key) for key in keys if keys.count(key) > 1}:
            raise PolicyError(f"Key given twice in the policy: {', '.join(sorted(duplicates))}.")
        return super().construct_mapping(node, deep=deep)


def parse_policy(text: str) -> Policy:
    try:
        return Policy.model_validate(yaml.load(text, Loader=_StrictLoader))
    except (yaml.YAMLError, ValidationError) as exc:
        raise PolicyError(f"The access policy is invalid: {exc}") from exc


def load_policy(path: Path | None = None) -> Policy:
    """The policy at ``path``, by default the one shipped with this package."""

    source = path if path is not None else files("juris_authz").joinpath("policy.yaml")
    return parse_policy(source.read_text(encoding="utf-8"))
