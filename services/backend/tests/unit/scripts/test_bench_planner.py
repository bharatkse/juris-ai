"""
Unit tests: scripts/python/bench_planner.py's golden routing set.

The live run calls real providers; what's tested here is the labeled set
itself (shape, coverage of the categories it exists for, agents the planner
can actually return) and the routing score.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from collections import Counter
from pathlib import Path
from types import ModuleType

import pytest

from core.enums import AgentTypeEnum, MessageRoleEnum

SERVER = Path(__file__).resolve().parents[3]
SCRIPT = SERVER / "scripts" / "python" / "bench_planner.py"


@pytest.fixture(scope="module")
def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bench_planner", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_the_golden_set_has_at_least_60_uniquely_named_cases(script: ModuleType) -> None:
    cases = script.load_golden()

    assert len(cases) >= 60
    assert len({case["id"] for case in cases}) == len(cases)


def test_the_golden_set_covers_every_category_it_exists_for(script: ModuleType) -> None:
    categories = Counter(case["category"] for case in script.load_golden())

    for category in (
        "legal",
        "contract",
        "multi",
        "follow-up",
        "ambiguous",
        "off-corpus",
        "unsupported-tool",
    ):
        assert categories[category] >= 4, category


def test_labels_name_only_agents_a_plan_can_contain(script: ModuleType) -> None:
    agents = {agent.value for agent in AgentTypeEnum}

    for case in script.load_golden():
        assert case["agents"], case["id"]
        assert set(case["agents"]) <= agents, case["id"]


def test_every_follow_up_carries_history_the_planner_accepts(script: ModuleType) -> None:
    follow_ups = [case for case in script.load_golden() if case["category"] == "follow-up"]

    for case in follow_ups:
        history = script._history(case)
        assert history, case["id"]
        assert history[-1].role == MessageRoleEnum.ASSISTANT


def test_tool_needs_are_recorded_for_every_case(script: ModuleType) -> None:
    raw = json.loads(script.GOLDEN_PATH.read_text(encoding="utf-8"))

    tools = Counter(case["tools"] for case in raw["cases"])
    assert tools["none"] >= 10
    assert sum(tools.values()) - tools["none"] >= 10


@pytest.mark.parametrize(
    ("label", "agents", "expected"),
    [
        (["legal"], ["legal"], True),
        (["contract", "legal"], ["legal", "contract"], True),
        (["contract", "legal"], ["legal"], False),
        (["legal"], ["contract"], False),
    ],
)
def test_routing_is_correct_only_for_the_same_agent_set(
    script: ModuleType, label: list[str], agents: list[str], expected: bool
) -> None:
    assert script.routing_correct({"agents": label}, agents) is expected


def test_an_unlabeled_sample_question_has_no_routing_score(script: ModuleType) -> None:
    assert script.routing_correct({"message": "x"}, ["legal"]) is None
