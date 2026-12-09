"""
HitlResumeService with chat.turn_lifecycle on: the resumed run carries the
paused run's execution id and originating message id (R24), and its answer
is stored with citations and sources plus RESPONSE_RETURNED (MSG-5).
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from agentic.orchestration.schemas.response import Citation, Source
from application.services.hitl_resume import HitlResumeService
from core.enums import HitlResumeStatusEnum
from core.runtime_config import RuntimeConfig, runtime_config_scope
from core.usage import record_llm_usage, usage_scope
from tests.unit.application.services.test_hitl_resume import (  # noqa: F401 -- fixtures
    _plan,
    _resume,
    authorization,
    loaded_action,
    orchestrator,
    refetched_action,
    repository,
    session,
    state,
    usage_service,
)

EXECUTION_ID = "e" * 32
CITATION = Citation(title="Constitution of India", source="constitution.pdf", reference="Art. 21")
SOURCE = Source(title="Constitution of India", uri="constitution.pdf")


def _answer(**overrides):
    values = {
        "content": "Sent, as approved.",
        "approval": None,
        "action": None,
        "citations": [CITATION],
        "sources": [SOURCE],
        "usage": SimpleNamespace(prompt_tokens=10, completion_tokens=5),
    }
    values.update(overrides)
    answer = SimpleNamespace(**values)

    async def resume(**_kwargs):
        with usage_scope():
            record_llm_usage(
                provider="groq",
                model="test",
                prompt_tokens=10,
                completion_tokens=5,
                total_tokens=15,
            )
        return answer

    return resume


@pytest.fixture
def compliance() -> MagicMock:
    compliance = MagicMock()
    compliance.record_response_returned = AsyncMock()
    return compliance


@pytest.fixture
def messages() -> MagicMock:
    messages = MagicMock()
    messages.get_by_id = AsyncMock(
        return_value=SimpleNamespace(id="evt-1", conversation_id="conv-1")
    )
    messages.create = AsyncMock(return_value=SimpleNamespace(id="evnt_resumed"))
    return messages


@pytest.fixture
def lifecycle_service(
    session,  # noqa: F811
    repository,  # noqa: F811
    orchestrator,  # noqa: F811
    authorization,  # noqa: F811
    usage_service,  # noqa: F811
    messages: MagicMock,
    compliance: MagicMock,
    loaded_action,  # noqa: F811
) -> HitlResumeService:
    loaded_action.execution_id = EXECUTION_ID
    orchestrator.resume = AsyncMock(side_effect=_answer())
    return HitlResumeService(
        session=session,
        agent_action_repository=repository,
        message_service=messages,
        orchestrator=orchestrator,
        action_workflow_service=MagicMock(),
        authorization_service=authorization,
        usage_service=usage_service,
        memory_extraction_scheduler=MagicMock(),
        compliance_log_service=compliance,
    )


@pytest.mark.asyncio
async def test_resume_runs_with_the_paused_runs_execution_and_message_ids(
    lifecycle_service: HitlResumeService,
    orchestrator,  # noqa: F811
) -> None:
    with runtime_config_scope(RuntimeConfig(chat_turn_lifecycle=True)):
        status = await _resume(lifecycle_service)

    assert status is HitlResumeStatusEnum.COMPLETED
    kwargs = orchestrator.resume.await_args.kwargs
    assert kwargs["execution_id"] == EXECUTION_ID
    assert kwargs["message_id"] == "evt-1"


@pytest.mark.asyncio
async def test_resumed_answer_stores_citations_and_sources(
    lifecycle_service: HitlResumeService,
    messages: MagicMock,
) -> None:
    with runtime_config_scope(RuntimeConfig(chat_turn_lifecycle=True)):
        await _resume(lifecycle_service)

    stored = messages.create.await_args.kwargs
    assert stored["citations"] == {
        "citations": [CITATION.model_dump(mode="json")],
        "sources": [SOURCE.model_dump(mode="json")],
    }
    assert stored["parent_message_id"] == "evt-1"


@pytest.mark.asyncio
async def test_resumed_answer_writes_response_returned_in_the_resume_commit(
    lifecycle_service: HitlResumeService,
    compliance: MagicMock,
    usage_service,  # noqa: F811
    session,  # noqa: F811
) -> None:
    with runtime_config_scope(RuntimeConfig(chat_turn_lifecycle=True)):
        await _resume(lifecycle_service)

    compliance.record_response_returned.assert_awaited_once()
    returned = compliance.record_response_returned.await_args.kwargs
    assert returned["message_id"] == "evnt_resumed"
    assert returned["conversation_id"] == "conv-1"
    assert returned["citation_count"] == 1
    assert returned["action_required"] is False
    # Keyed by the resumed turn's own request id, like its usage.
    usage_request_id = usage_service.record.await_args.kwargs["request_id"]
    assert str(returned["request_id"]) == usage_request_id
    session.commit.assert_awaited()


@pytest.mark.asyncio
async def test_resumed_answer_without_citations_stores_none(
    lifecycle_service: HitlResumeService,
    orchestrator,  # noqa: F811
    messages: MagicMock,
) -> None:
    orchestrator.resume = AsyncMock(side_effect=_answer(citations=[], sources=[]))

    with runtime_config_scope(RuntimeConfig(chat_turn_lifecycle=True)):
        await _resume(lifecycle_service)

    assert messages.create.await_args.kwargs["citations"] is None


@pytest.mark.asyncio
async def test_flag_off_resume_is_unchanged(
    lifecycle_service: HitlResumeService,
    orchestrator,  # noqa: F811
    messages: MagicMock,
    compliance: MagicMock,
) -> None:
    await _resume(lifecycle_service)

    assert "execution_id" not in orchestrator.resume.await_args.kwargs
    assert "message_id" not in orchestrator.resume.await_args.kwargs
    assert "citations" not in messages.create.await_args.kwargs
    compliance.record_response_returned.assert_not_awaited()
