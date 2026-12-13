"""
Tests for planning prompt construction.
"""

from __future__ import annotations

from agentic.planning.prompts.planning import PlanningPromptBuilder
from core.dto.clients.llm import LLMRequestDTO
from core.dto.planning import AgentCapabilityDTO, PlanningRequestDTO
from core.dto.user_memory import UserMemoryContextItem
from core.enums import AgentTypeEnum, MessageRoleEnum, UserMemoryKindEnum
from core.models.conversation import ConversationMessageSchema
from core.utils.prompt_safety import REFERENCE_FRAMING


def test_build_creates_planning_request() -> None:
    """
    Build a planning LLM request from the user's request.
    """

    builder = PlanningPromptBuilder()

    request = PlanningRequestDTO(
        message="Review this contract and identify risks.",
    )

    llm_request = builder.build(
        request=request,
    )

    assert isinstance(
        llm_request,
        LLMRequestDTO,
    )

    assert len(llm_request.messages) == 2

    system_message = llm_request.messages[0]
    user_message = llm_request.messages[1]

    assert system_message.role is MessageRoleEnum.SYSTEM
    assert system_message.content

    assert user_message.role is MessageRoleEnum.USER
    assert "Review this contract and identify risks." in (user_message.content)


def test_build_does_not_require_preclassified_intent() -> None:
    """
    Planning prompt construction must not require a separately
    classified intent.
    """

    builder = PlanningPromptBuilder()

    request = PlanningRequestDTO(
        message="What does the limitation period mean?",
    )

    llm_request = builder.build(
        request=request,
    )

    user_message = llm_request.messages[-1]

    assert "Detected intent:" not in user_message.content
    assert "What does the limitation period mean?" in (user_message.content)


def test_build_includes_conversation_history() -> None:
    ...
    builder = PlanningPromptBuilder()

    request = PlanningRequestDTO(
        message="Now identify the risks.",
        history=(
            # Use your existing ConversationMessageSchema fields here
            # if the constructor differs in your project.
        ),
    )

    builder.build(
        request=request,
    )


def test_build_inserts_a_memory_block_as_its_own_user_message_between_system_and_history() -> None:
    """
    request.user_memory renders as its own USER-role reference block
    (review S6: SYSTEM holds only text we wrote), positioned after the
    fixed planning system prompt and before conversation history -- never
    folded into history, where it could be mistaken for something the
    user just said.
    """

    builder = PlanningPromptBuilder()

    memory = (
        UserMemoryContextItem(
            id="umem_" + "a" * 32,
            kind=UserMemoryKindEnum.PREFERENCE,
            content="Prefers concise answers",
        ),
    )

    request = PlanningRequestDTO(
        message="Summarize this judgment.",
        history=(ConversationMessageSchema(role=MessageRoleEnum.USER, content="earlier"),),
        user_memory=memory,
    )

    llm_request = builder.build(request=request)

    assert len(llm_request.messages) == 4

    system_message, memory_message, history_message, user_message = llm_request.messages

    assert system_message.role is MessageRoleEnum.SYSTEM
    assert memory_message.role is MessageRoleEnum.USER
    assert memory_message.content.startswith(f"{REFERENCE_FRAMING}\n<user_memory>\n")
    assert "Prefers concise answers" in memory_message.content
    assert "Prefers concise answers" not in system_message.content
    assert history_message.content == "earlier"
    assert user_message.role is MessageRoleEnum.USER


def test_build_omits_the_memory_message_entirely_when_there_is_nothing_to_inject() -> None:
    builder = PlanningPromptBuilder()

    request = PlanningRequestDTO(
        message="Summarize this judgment.",
    )

    llm_request = builder.build(request=request)

    assert len(llm_request.messages) == 2
    # The template names the tag when it explains it; no block is rendered.
    assert all("<user_memory>\n" not in message.content for message in llm_request.messages)


def test_build_inserts_the_agent_capabilities_after_the_instructions_and_before_memory() -> None:
    """
    request.agent_capabilities renders as its own SYSTEM message right
    after the planning instructions: part of the instructions, never
    history, and ahead of the user's memory (a USER reference block).
    """

    builder = PlanningPromptBuilder()

    request = PlanningRequestDTO(
        message="Summarize this judgment.",
        history=(ConversationMessageSchema(role=MessageRoleEnum.USER, content="earlier"),),
        user_memory=(
            UserMemoryContextItem(
                id="umem_" + "b" * 32,
                kind=UserMemoryKindEnum.PREFERENCE,
                content="Prefers concise answers",
            ),
        ),
        agent_capabilities=(
            AgentCapabilityDTO(agent=AgentTypeEnum.LEGAL, description="Legal questions."),
        ),
    )

    messages = builder.build(request=request).messages

    assert [message.role for message in messages] == [
        MessageRoleEnum.SYSTEM,
        MessageRoleEnum.SYSTEM,
        MessageRoleEnum.USER,
        MessageRoleEnum.USER,
        MessageRoleEnum.USER,
    ]
    assert messages[1].content.startswith("## Available Agents")
    assert "### `legal`\nLegal questions." in messages[1].content
    assert "<user_memory>" in messages[2].content


def test_the_system_prompt_states_the_step_limit() -> None:
    """A7: the planner is told the limit the validator enforces."""

    llm_request = PlanningPromptBuilder(max_steps=4).build(
        request=PlanningRequestDTO(message="Compare three acts."),
    )

    system_prompt = llm_request.messages[0].content
    assert "at most 4 steps" in system_prompt


def test_the_default_prompt_states_the_default_limit() -> None:
    llm_request = PlanningPromptBuilder().build(
        request=PlanningRequestDTO(message="Compare three acts."),
    )

    assert "at most 6 steps" in llm_request.messages[0].content


def _history(*turns: tuple[MessageRoleEnum, str]) -> tuple[ConversationMessageSchema, ...]:
    return tuple(ConversationMessageSchema(role=role, content=text) for role, text in turns)


def _history_messages(builder: PlanningPromptBuilder, request: PlanningRequestDTO) -> list:
    messages = builder.build(request=request).messages
    return [m for m in messages[1:-1] if m.role is not MessageRoleEnum.SYSTEM]


def test_the_planner_sees_only_recent_history_with_short_assistant_turns() -> None:
    """
    PLANNER_HISTORY_*: it routes, so it gets the recent topic, not every
    earlier answer in full (8-13 s off a local plan with two earlier turns,
    same routing accuracy; 2026-12-07).
    """

    long_answer = "Article 21 protects life and personal liberty. " * 40
    builder = PlanningPromptBuilder(history_max_messages=4, history_assistant_chars=300)
    request = PlanningRequestDTO(
        message="Does it apply to private hospitals?",
        history=_history(
            (MessageRoleEnum.USER, "oldest question"),
            (MessageRoleEnum.ASSISTANT, "oldest answer"),
            (MessageRoleEnum.USER, "What is Article 21?"),
            (MessageRoleEnum.ASSISTANT, long_answer),
            (MessageRoleEnum.USER, "And Article 14?"),
            (MessageRoleEnum.ASSISTANT, "Equality before the law."),
        ),
    )

    history = _history_messages(builder, request)

    assert [m.content for m in history][0] == "What is Article 21?"
    assert len(history) == 4
    assert history[1].content.startswith("Article 21 protects")
    assert history[1].content.endswith(" ...")
    assert len(history[1].content) <= 300 + 4
    # User messages and short answers are never cut.
    assert history[2].content == "And Article 14?"
    assert history[3].content == "Equality before the law."
    # The request itself is untouched and last.
    assert (
        builder.build(request=request)
        .messages[-1]
        .content.endswith("Does it apply to private hospitals?")
    )


def test_without_limits_the_planner_keeps_the_whole_history() -> None:
    long_answer = "x" * 2000
    request = PlanningRequestDTO(
        message="next",
        history=_history(
            (MessageRoleEnum.USER, "q1"),
            (MessageRoleEnum.ASSISTANT, long_answer),
            (MessageRoleEnum.USER, "q2"),
            (MessageRoleEnum.ASSISTANT, "a2"),
            (MessageRoleEnum.USER, "q3"),
        ),
    )

    history = _history_messages(PlanningPromptBuilder(), request)

    assert [m.content for m in history] == ["q1", long_answer, "q2", "a2", "q3"]


def test_zero_history_messages_drops_the_history() -> None:
    request = PlanningRequestDTO(message="next", history=_history((MessageRoleEnum.USER, "q1")))

    assert _history_messages(PlanningPromptBuilder(history_max_messages=0), request) == []
