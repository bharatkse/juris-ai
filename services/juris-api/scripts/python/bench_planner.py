"""
Benchmark the planner's LLM call on Groq vs local Ollama (review R18).

Runs the real LLM planner (LLMPlanGenerator: the real planning prompt, the
agent-capability block read from the agent_policies table, the real
structured-output schema) against each provider on the same sample
questions, validates every plan with the real ExecutionPlanValidator, and
reports per provider: success rate, latency (p50/p95/max), token usage and
the errors seen. Nothing is executed and nothing is written.

It exists to inform the R18 decision (keep the planner on local Ollama,
move it to Groq, or fail over between them); it doesn't change the wiring.

Usage (from services/juris-api/, services on the host):

    DB_HOST=localhost REDIS_HOST=localhost \\
    LLM_LOCAL_BASE_URL=http://localhost:11434 \\
    PYTHONPATH=src poetry run python scripts/python/bench_planner.py \\
        [--providers groq local] [--start 0] [--count 20] \\
        [--timeout 180] [--out bench_planner.jsonl] [--report] \\
        [--golden] [--local-model qwen3:4b] [--pause 25]

Each run appends one JSON line per call to --out, so a long local run can
be split into slices (--start/--count); --report summarizes the file.

--golden runs the labeled routing set (planner_routing_golden.json: Indian
legal questions, contract work, multi-agent requests, multi-turn follow-ups
with history, ambiguous, off-corpus and unsupported-tool requests) instead of
QUESTIONS, and scores each plan's agent set against the label; --report then
adds routing accuracy per provider and category. --local-model overrides
LLM_LOCAL_MODEL for this process only (no setting or default changes).

Makes real provider calls: Groq calls count against the API key's quota
(about 2-3k tokens per plan). --pause waits between calls, to stay under a
per-minute token limit (Groq on-demand: 8k TPM, so about 25 s per plan).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import time
from pathlib import Path
from typing import Any

from adapters.persistence.sqlalchemy.session import session_factory
from agentic.planning.capabilities import AgentCapabilityCatalog
from agentic.planning.llm_planner import LLMPlanGenerator
from agentic.planning.prompts.planning import PlanningPromptBuilder
from agentic.planning.validator import ExecutionPlanValidator
from agentic.policy.agent_policy import StaticAgentPolicyProvider
from agentic.policy.schemas import AgentPolicy
from application.authorization.approval_lifecycle.verifier import ApprovalRecordVerifier
from config.llm_providers import llm_spec
from config.settings import get_settings
from core.constants import DEFAULT_USER_ROLE
from core.dto.planning import PlanningRequestDTO
from core.enums import MessageRoleEnum
from core.llm_models import LOCAL_PROVIDER
from core.models.conversation import ConversationMessageSchema
from core.usage import usage_scope
from wiring.factories.access_policy import feature_flags, get_policy_engine
from wiring.factories.agents import register_agents
from wiring.factories.clients import create_clients
from wiring.factories.llm_resolver import build_llm_resolver
from wiring.factories.registries import create_registries
from wiring.factories.tools import register_tools

# Mixed on purpose: statute look-ups, multi-part questions, contract work,
# and requests no agent can serve (the planner should decline, not invent).
QUESTIONS = [
    "What does Section 66A of the IT Act 2000 say?",
    "Explain the punishment for identity theft under the IT Act.",
    "Is Article 21 of the Constitution applicable to private companies?",
    "What reservations does the Reservation Act 1985 provide for?",
    "Compare Article 14 and Article 15 of the Constitution.",
    "Summarise the fundamental rights in Part III of the Constitution.",
    "Which section of the IT Act covers cyber terrorism, and what is the penalty?",
    "Review this clause: 'The vendor shall not be liable for any indirect loss.'",
    "What should a non-disclosure agreement between two startups include?",
    "Compare a limitation of liability clause with an indemnity clause.",
    "Is an electronic signature valid for a rental agreement in India?",
    "What remedies does a company have if its database is hacked?",
    "Explain Section 43 of the IT Act and how compensation is assessed.",
    "Can a state government make reservations in promotions?",
    "What are the duties of an intermediary under the IT Act?",
    "Draft the key points for a termination clause in an employment contract.",
    "Check my email for updates on case 84021.",
    "Book a meeting with opposing counsel next Tuesday.",
    "What is the weather in Delhi today?",
    "Hi, what can you help me with?",
]


GOLDEN_PATH = Path(__file__).with_name("planner_routing_golden.json")


def load_golden(path: Path = GOLDEN_PATH) -> list[dict[str, Any]]:
    """The labeled routing cases, as {id, category, message, history, agents, tools}."""

    cases: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))["cases"]
    return cases


def _cases(args: argparse.Namespace) -> list[dict[str, Any]]:
    if args.golden:
        cases = load_golden()
    else:
        cases = [
            {"id": f"q{index}", "category": "sample", "message": question}
            for index, question in enumerate(QUESTIONS)
        ]
    return cases[args.start : args.start + args.count]


def _history(case: dict[str, Any]) -> tuple[ConversationMessageSchema, ...]:
    return tuple(
        ConversationMessageSchema(role=MessageRoleEnum(role), content=content)
        for role, content in case.get("history", ())
    )


def routing_correct(case: dict[str, Any], agents: list[str]) -> bool | None:
    """Whether the plan's agent set equals the label; None for an unlabeled case."""

    if "agents" not in case:
        return None
    return set(agents) == set(case["agents"])


def _registries() -> Any:
    """Agents and tools registered as in create_ai_orchestrator(), for the capability block."""

    settings = get_settings()
    clients = create_clients(settings=settings)
    registries = create_registries(mcp_registry=clients.mcp_registry)
    register_tools(
        clients=clients,
        registries=registries,
        approval_service=ApprovalRecordVerifier(session_factory=session_factory),
    )
    register_agents(settings=settings, clients=clients, registries=registries)
    return registries


def _member_policies() -> StaticAgentPolicyProvider:
    """What each agent may use for an ordinary user."""

    engine = get_policy_engine()
    return StaticAgentPolicyProvider(
        policies={
            agent: AgentPolicy(
                agent_id=agent,
                allowed_tools=engine.allowed_tools(
                    role=DEFAULT_USER_ROLE, agent=agent, attributes=feature_flags()
                ),
            )
            for agent in engine.policy.agents
        }
    )


def _planner(llm_client: Any, registries: Any, *, timeout: float) -> LLMPlanGenerator:
    settings = get_settings()

    return LLMPlanGenerator(
        llm_client=llm_client,
        prompt_builder=PlanningPromptBuilder(max_steps=settings.agent_policy.PLAN_MAX_STEPS),
        capability_catalog=AgentCapabilityCatalog(
            agent_registry=registries.agent_registry,
            tool_registry=registries.tool_registry,
            agent_policy_provider=_member_policies(),
        ),
        timeout_seconds=timeout,
    )


async def _run(args: argparse.Namespace) -> None:
    settings = get_settings()
    resolver = build_llm_resolver(settings=settings)
    validator = ExecutionPlanValidator(max_steps=settings.agent_policy.PLAN_MAX_STEPS)
    cases = _cases(args)
    out = Path(args.out)
    registries = _registries()

    for provider in args.providers:
        client = resolver.client_for(provider, settings.llm.default_model_for(provider))
        planner = _planner(client, registries, timeout=args.timeout)

        for index, case in enumerate(cases):
            if index and args.pause:
                await asyncio.sleep(args.pause)

            record: dict[str, Any] = {
                "provider": provider,
                "model": client.model,
                "id": case["id"],
                "category": case["category"],
                "question": case["message"],
                "history_messages": len(case.get("history", ())),
            }
            started = time.monotonic()
            meter = None

            try:
                with usage_scope() as meter:
                    plan = await planner.generate(
                        request=PlanningRequestDTO(
                            message=case["message"],
                            history=_history(case),
                            user_memory=(),
                        ),
                    )
                validator.validate(plan)
                agents = sorted({str(step.agent) for step in plan.steps})
                record.update(
                    ok=True,
                    steps=len(plan.steps),
                    intent=str(plan.intent),
                    agents=agents,
                    expected=case.get("agents"),
                    correct=routing_correct(case, agents),
                )
            except Exception as exc:
                record.update(
                    ok=False,
                    error=type(exc).__name__,
                    detail=str(exc)[:200],
                    expected=case.get("agents"),
                    correct=False if "agents" in case else None,
                )
            finally:
                record["seconds"] = round(time.monotonic() - started, 2)

            record["tokens"] = meter.total_tokens if meter is not None else 0
            print(json.dumps(record), flush=True)

            with out.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record) + "\n")


def _percentile(sorted_values: list[float], fraction: float) -> float:
    return sorted_values[min(len(sorted_values) - 1, round(fraction * (len(sorted_values) - 1)))]


def _report(path: Path) -> None:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    by_provider: dict[str, list[dict[str, Any]]] = {}

    for row in rows:
        by_provider.setdefault(f"{row['provider']} ({row['model']})", []).append(row)

    print(
        "| Provider | Calls | Valid plans | Routing correct | p50 s | p95 s | max s | mean tokens | Errors |"
    )
    print("|---|---|---|---|---|---|---|---|---|")

    for name, results in by_provider.items():
        seconds = sorted(row["seconds"] for row in results)
        ok = sum(1 for row in results if row["ok"])
        labeled = [row for row in results if row.get("correct") is not None]
        correct = sum(1 for row in labeled if row["correct"])
        errors: dict[str, int] = {}
        for row in results:
            if not row["ok"]:
                errors[row["error"]] = errors.get(row["error"], 0) + 1
        tokens = [row["tokens"] for row in results if row["tokens"]]
        routing = (
            f"{correct}/{len(labeled)} ({100 * correct / len(labeled):.0f}%)" if labeled else "-"
        )

        print(
            f"| {name} | {len(results)} | {ok}/{len(results)} ({100 * ok / len(results):.0f}%) "
            f"| {routing} | {statistics.median(seconds):.1f} | {_percentile(seconds, 0.95):.1f} "
            f"| {seconds[-1]:.1f} | {statistics.mean(tokens) if tokens else 0:.0f} "
            f"| {', '.join(f'{k} x{v}' for k, v in errors.items()) or '-'} |"
        )

    labeled_rows = [row for row in rows if row.get("correct") is not None]
    if not labeled_rows:
        return

    categories = sorted({row["category"] for row in labeled_rows})
    print()
    print("| Provider | " + " | ".join(categories) + " |")
    print("|---|" + "---|" * len(categories))
    for name, results in by_provider.items():
        cells = []
        for category in categories:
            in_category = [
                row
                for row in results
                if row["category"] == category and row.get("correct") is not None
            ]
            right = sum(1 for row in in_category if row["correct"])
            cells.append(f"{right}/{len(in_category)}" if in_category else "-")
        print(f"| {name} | " + " | ".join(cells) + " |")

    print()
    print("Misses:")
    for name, results in by_provider.items():
        for row in results:
            if row.get("correct") is False:
                got = row.get("agents") or row.get("error")
                print(f"- {name} {row['id']}: expected {row['expected']}, got {got}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--providers", nargs="+", default=[llm_spec().defaults.internal.provider, LOCAL_PROVIDER]
    )
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--count", type=int, default=1000)
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--out", default="bench_planner.jsonl")
    parser.add_argument("--report", action="store_true", help="Summarize --out and exit.")
    parser.add_argument("--golden", action="store_true", help="Run the labeled routing set.")
    parser.add_argument("--pause", type=float, default=0.0, help="Seconds between calls.")
    parser.add_argument(
        "--local-model", help="LLM_LOCAL_MODEL for this run only, one already pulled."
    )
    args = parser.parse_args()

    if args.local_model:
        # This process only; nothing is persisted. Imports may already have
        # cached the settings, so drop the cache before the run reads them.
        os.environ["LLM_LOCAL_MODEL"] = args.local_model
        get_settings.cache_clear()

    if args.report:
        _report(Path(args.out))
        return

    asyncio.run(_run(args))


if __name__ == "__main__":
    main()
