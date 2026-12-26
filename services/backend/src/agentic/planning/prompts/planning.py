"""
Planning prompt builder.
"""

from __future__ import annotations

from agentic.agents.prompts.token_budget import fit_to_budget, limits_for
from agentic.agents.prompts.user_memory import render_user_memory_block
from agentic.planning.prompts.agent_capabilities import render_agent_capabilities
from agentic.planning.validator import DEFAULT_MAX_PLAN_STEPS
from core.dto.clients.llm import LLMMessageDTO, LLMRequestDTO
from core.dto.message import MessageDTO
from core.dto.planning import PlanningRequestDTO
from core.enums import MessageRoleEnum

from .base import BasePromptBuilder


class PlanningPromptBuilder(
    BasePromptBuilder[PlanningRequestDTO],
):
    """
    Builds prompts for execution plan generation.

    The planning prompt is responsible for generating the
    complete execution plan in a single LLM call, including
    intent, execution mode, steps, and dependencies.
    """

    template_name = "planning.md"

    def __init__(
        self,
        *,
        max_steps: int = DEFAULT_MAX_PLAN_STEPS,
        budget_model: str | None = None,
        history_max_messages: int | None = None,
        history_assistant_chars: int | None = None,
    ) -> None:
        # The planner only routes: it needs the recent turns' topic, not
        # every earlier answer in full. Keep the last history_max_messages
        # messages and the first history_assistant_chars of each assistant
        # message (None: no limit). Measured 2026-12-07 on the CPU dev host
        # (two earlier turns): a local plan took 8-13 s less, with the same
        # routing on the golden routing cases, for qwen3:8b, qwen3:4b and
        # Groq (settings.llm.PLANNER_HISTORY_*).
        self._history_max_messages = history_max_messages
        self._history_assistant_chars = history_assistant_chars
        # With a model (ROUTING_LLM_PROVIDER=local), the history is trimmed
        # oldest first so the whole request fits that model's token budget
        # (config/llm_providers.yaml); the system blocks and the request itself
        # are never trimmed. None: no trimming, the default routing as before.
        self._budget_model = budget_model
        # The same limit ExecutionPlanValidator enforces, so the model
        # plans within it instead of having its plan refused.
        self._system_prompt = (
            self.load_template(self.template_name)
            + "\n\n## Step Limit\n\n"
            + f"A plan may have at most {max_steps} steps. Combine related work "
            + "into fewer steps rather than exceed this limit."
        )

    def build(
        self,
        *,
        request: PlanningRequestDTO,
        budget_model: str | None | object = ...,
    ) -> LLMRequestDTO:
        """
        Build an execution planning request.

        The agents the plan may use, and the tools each one's policy
        allows (``request.agent_capabilities``), follow the planning
        instructions as their own SYSTEM message. They're generated per
        request, never written into planning.md, so they match what the
        runtime enforces.
        """

        capabilities_block = render_agent_capabilities(request.agent_capabilities)
        memory_block = render_user_memory_block(request.user_memory)
        history = self._fit_history(
            budget_model=self._budget_model if budget_model is ... else budget_model,
            request=request,
            fixed="\n\n".join((self._system_prompt, capabilities_block or "", memory_block or "")),
        )

        return LLMRequestDTO(
            messages=(
                LLMMessageDTO(
                    role=MessageRoleEnum.SYSTEM,
                    content=self._system_prompt,
                ),
                *(
                    (
                        LLMMessageDTO(
                            role=MessageRoleEnum.SYSTEM,
                            content=capabilities_block,
                        ),
                    )
                    if capabilities_block
                    else ()
                ),
                # Its own USER-role reference block (review S6: SYSTEM
                # holds only text we wrote), after the system prompt and
                # before the history -- never a history message, which
                # would let it be treated as something the user just said.
                *(
                    (
                        LLMMessageDTO(
                            role=MessageRoleEnum.USER,
                            content=memory_block,
                        ),
                    )
                    if memory_block
                    else ()
                ),
                *(
                    LLMMessageDTO(
                        role=message.role,
                        content=message.content,
                    )
                    for message in history
                ),
                LLMMessageDTO(
                    role=MessageRoleEnum.USER,
                    content=("User request:\n" f"{request.message}"),
                ),
            ),
        )

    def _recent(self, history: tuple[MessageDTO, ...]) -> tuple[MessageDTO, ...]:
        """The planner's view of the history: recent, with short assistant turns."""

        if self._history_max_messages is not None:
            history = history[-self._history_max_messages :] if self._history_max_messages else ()
        limit = self._history_assistant_chars
        if limit is None:
            return history
        return tuple(
            MessageDTO(role=message.role, content=f"{message.content[:limit].rstrip()} ...")
            if message.role == MessageRoleEnum.ASSISTANT and len(message.content) > limit
            else message
            for message in history
        )

    def _fit_history(
        self,
        *,
        budget_model: object,
        request: PlanningRequestDTO,
        fixed: str,
    ) -> tuple[MessageDTO, ...]:
        history = self._recent(
            tuple(
                MessageDTO(role=message.role, content=message.content)
                for message in request.history
            )
        )
        if not isinstance(budget_model, str) or not history:
            return history

        kept, _, _ = fit_to_budget(
            system_prompt=f"{fixed}\n\nUser request:\n{request.message}",
            history=history,
            context=(),
            model=budget_model,
            reserved_output_tokens=limits_for(budget_model).max_output_tokens,
            segments={"planner_system": fixed, "planner_request": request.message},
        )
        return tuple(kept)
