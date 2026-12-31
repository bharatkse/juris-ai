"""
A failed step's error is logged by the orchestrator as plain text
(`failed_steps[].error`, `step_errors`) and saved with the agent state, so it
must hold no value the exception was raised about.
"""

from __future__ import annotations

import logging
from unittest.mock import MagicMock

import pytest
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError

from adapters.observability.logger import _build_formatter
from core.enums import ExecutionStatusEnum
from core.exceptions.client import ClientProviderError
from tests.unit.agentic.agents.runtime.test_delegation import _llm, _Runtime
from tests.unit.agentic.agents.runtime.test_reasoning_retry import _request

MARKER = "marker.person@example.com"


def _validation_error() -> Exception:
    class Model(BaseModel):
        count: int

    try:
        Model.model_validate({"count": MARKER})
    except ValueError as exc:
        return exc
    raise AssertionError


def _chained() -> Exception:
    error = RuntimeError(f"failed for {MARKER}")
    error.__cause__ = ValueError(MARKER)
    return error


ERRORS = [
    IntegrityError("INSERT", None, Exception(f"Key (email)=({MARKER}) already exists")),
    _validation_error(),
    ClientProviderError(message=f"The provider said: {MARKER}"),
    RuntimeError(MARKER),
    _chained(),
]


@pytest.mark.parametrize("raised_by", ["the model call", "the runtime"])
@pytest.mark.parametrize("error", ERRORS, ids=lambda error: type(error).__name__)
async def test_a_failed_steps_error_holds_no_value(
    error: Exception,
    raised_by: str,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    llm = _llm()
    runtime = _Runtime(legal=llm, contract=_llm())
    handle = await runtime.execution.start(agent_id="legal", request=_request())
    if raised_by == "the model call":
        llm.generate_structured.side_effect = error
    else:
        monkeypatch.setattr(handle._lifecycle, "begin_step", MagicMock(side_effect=error))

    with caplog.at_level(logging.DEBUG):
        result = await handle.reason()

    assert result.status is ExecutionStatusEnum.FAILED
    assert type(error).__name__ in str(result.error)
    assert MARKER not in str(result.error)
    # The runtime's own lines about it, traceback included, as written.
    assert caplog.records
    for fmt in ("json", "text"):
        written = "".join(_build_formatter(fmt).format(record) for record in caplog.records)
        assert MARKER not in written
