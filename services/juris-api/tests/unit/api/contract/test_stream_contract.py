"""
/chat/stream's ``complete`` event, built the way ChatService builds it
(``_complete_metadata`` over a real OrchestratorResponse), validated
against the schema the route publishes in OpenAPI.

The byte golden for /chat/stream (test_response_goldens.py) feeds a
hand-written metadata dict that predates the published schema; this test
covers what the service actually sends.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from agentic.orchestration.schemas.response import (
    ApprovalResponse,
    Citation,
    OrchestratorResponse,
    ResponseMetadata,
    ResponseTokenUsage,
    Source,
)
from api.schemas.chat import ChatStreamResponse
from api.utilities.streaming import encode_sse_event
from application.services.chat import _complete_metadata
from core.enums import ApprovalStatusEnum
from core.quota import QuotaWindowStatus
from main import app

CONV_ID = "conv_" + "2" * 32
USER_MSG_ID = "msg_" + "3" * 32
ASSISTANT_MSG_ID = "msg_" + "4" * 32


def _stream_validator() -> Draft202012Validator:
    spec = app.openapi()
    media = spec["paths"]["/api/v1/chat/stream"]["post"]["responses"]["200"]["content"]
    schema = media["text/event-stream"]["schema"]
    return Draft202012Validator({**schema, "components": spec["components"]})


def _complete_event(
    response: OrchestratorResponse,
    usage_warning: QuotaWindowStatus | None,
) -> dict[str, Any]:
    frame = encode_sse_event(
        ChatStreamResponse(
            content="",
            is_final=True,
            metadata=_complete_metadata(
                response=response,
                conversation_id=CONV_ID,
                user_message_id=USER_MSG_ID,
                assistant_message_id=ASSISTANT_MSG_ID,
                usage_warning=usage_warning,
            ),
        ),
        event_name="complete",
    )
    (data,) = (line for line in frame.splitlines() if line.startswith("data: "))
    return json.loads(data.removeprefix("data: "))


@pytest.mark.parametrize(
    ("response", "usage_warning"),
    [
        (OrchestratorResponse(content="Answer.", conversation_id=CONV_ID), None),
        (
            OrchestratorResponse(
                content="Article 21 protects life and personal liberty.",
                conversation_id=CONV_ID,
                citations=[
                    Citation(
                        title="Constitution of India",
                        source="constitution.pdf",
                        reference="Article 21",
                        page=12,
                    ),
                ],
                sources=[Source(title="Constitution of India", type="pdf")],
                usage=ResponseTokenUsage(
                    provider="groq", model="m", prompt_tokens=10, total_tokens=10
                ),
                metadata=ResponseMetadata(agents=["legal"], workflow="legal_research"),
                approval=ApprovalResponse(
                    approval_id="appr_" + "6" * 32,
                    status=ApprovalStatusEnum.WAITING,
                    expires_at=datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC),
                ),
            ),
            QuotaWindowStatus(
                window="weekly",
                used=8_500_000,
                limit=10_000_000,
                resets_at=datetime(2026, 1, 4, 18, 30, tzinfo=UTC),
            ),
        ),
    ],
    ids=["defaults", "full"],
)
def test_complete_event_matches_the_published_schema(
    response: OrchestratorResponse,
    usage_warning: QuotaWindowStatus | None,
) -> None:
    event = _complete_event(response, usage_warning)

    _stream_validator().validate(event)
    assert (event["metadata"]["usage_warning"] is None) is (usage_warning is None)


@pytest.mark.parametrize(
    ("component", "field"),
    [
        ("ChatResponse", "user_event"),
        ("ChatResponse", "assistant_event"),
        ("MessageResponse", "parent_event_id"),
    ],
)
def test_deprecated_aliases_are_marked_in_the_spec(component: str, field: str) -> None:
    schemas = app.openapi()["components"]["schemas"]
    (name,) = [n for n in schemas if n == component or n.startswith(f"{component}-")][:1]
    assert schemas[name]["properties"][field].get("deprecated") is True
