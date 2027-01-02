"""
Tool execution service.

This module contains the runtime service responsible for executing
agent-callable tools.

ToolExecutionService is intentionally independent of:
    - LangGraph
    - agent lifecycle state
    - agent policy
    - authorization
    - HITL approval
    - planning
    - agent delegation

Its responsibility is limited to:

    Agent action
        ↓
    Tool resolution
        ↓
    Parameter validation (the tool's params_model)
        ↓
    Tool execution
        ↓
    ToolResult

Parameters come from the model, so they are untrusted: they are validated
and bounded before the tool runs, and a failure is reported to the model
as a short message naming only fields and constraints -- never the raw
exception text or the rejected values, which could carry injected text
back into the next prompt. The full exception is logged instead.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ValidationError

from adapters.observability.logger import get_logger
from agentic.registry.protocols import ToolRegistryProtocol
from agentic.tools.base import Tool
from agentic.tools.result import (
    NEEDS_CONFIRMATION_KEY,
    NOT_SENT_KEY,
    OUTCOME_UNKNOWN_KEY,
    REFUSED_KEY,
    ToolEvidence,
    ToolResult,
)
from core.constants import NOT_SENT_REASON_KEY, RETRY_AT_KEY
from core.dto.clients.mcp import MCPCallOutcome
from core.exceptions.mcp import MCPOutcomeUnknownError, MCPToolCallError

logger = get_logger(__name__)

# A parameter name is echoed back to the model only if it looks like an
# identifier; anything else is model-supplied text and is not repeated.
_PARAMETER_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")

_BOUND_MESSAGES = {
    "less_than_equal": ("le", "must be <= {}"),
    "less_than": ("lt", "must be < {}"),
    "greater_than_equal": ("ge", "must be >= {}"),
    "greater_than": ("gt", "must be > {}"),
    "string_too_short": ("min_length", "must be at least {} characters"),
    "string_too_long": ("max_length", "must be at most {} characters"),
}


class ToolExecutionService:
    """
    Executes an agent-callable tool resolved from ToolRegistry.

    This service is stateless and safe to reuse across concurrent
    executions.

    Responsibilities:
        - resolve a tool from ToolRegistry
        - invoke Tool.execute()
        - convert execution outcomes into ToolResult

    This service does not:
        - evaluate agent policy
        - perform user/tenant authorization
        - evaluate HITL approval
        - execute agents
        - perform planning
        - manage agent lifecycle state
        - mutate LangGraph state
        - retain request-scoped state
    """

    # Generic source classification by tool name -- this service does
    # not otherwise know anything tool-specific, and this mapping is
    # deliberately narrow (retrieval-shaped tools only) rather than a
    # step toward per-tool business logic living here.
    _SOURCE_BY_TOOL: dict[str, str] = {
        "retriever": "document",
    }

    def __init__(
        self,
        *,
        tool_registry: ToolRegistryProtocol,
    ) -> None:
        self._tool_registry = tool_registry

    async def execute(
        self,
        *,
        tool_name: str,
        parameters: dict[str, Any],
        approval_token: str | None = None,
    ) -> ToolResult:
        """
        Resolve and execute one tool invocation.

        approval_token is passed through to a gated tool (GATED_TOOLS) as
        its ``approval_token`` argument; the tool verifies it. It never
        comes from the model: params_model forbids unknown parameters,
        and only the approval resume path (Executor.run_approved_tool())
        sets it.

        Tool resolution failures are intentionally allowed to propagate
        because they indicate that the requested tool is unavailable
        or incorrectly configured.

        Tool execution failures are converted into a failed ToolResult
        so callers can continue handling the result through the normal
        tool-execution boundary.
        """

        tool = self._tool_registry.resolve(
            key=tool_name,
        )

        params_or_error = self._validate(tool=tool, tool_name=tool_name, parameters=parameters)

        if isinstance(params_or_error, ToolResult):
            return params_or_error

        arguments = params_or_error.model_dump(exclude_unset=True)

        if approval_token is not None:
            arguments["approval_token"] = approval_token

        try:
            # exclude_unset: the tool's own execute() defaults apply to
            # anything the model didn't pass.
            content = await tool.execute(**arguments)

        except MCPOutcomeUnknownError:
            # The call was sent and may have run. Marked, so the runtime
            # ends the step instead of offering the model another try.
            logger.warning(
                "Tool call outcome unknown; it will not be retried: tool=%s.",
                tool_name,
            )
            failed = self._failed(
                tool_name=tool_name,
                error=f"The outcome of tool '{tool_name}' is unknown.",
                error_type=MCPOutcomeUnknownError.__name__,
            )
            failed.execution_metadata[OUTCOME_UNKNOWN_KEY] = True
            return failed

        except MCPToolCallError as exc:
            # "Not sent" is worth telling the model: it can say that nothing
            # happened, instead of only that something failed.
            logger.warning(
                "MCP tool call failed: tool=%s outcome=%s.",
                tool_name,
                exc.outcome.value if exc.outcome else None,
            )
            not_sent = exc.outcome in (
                MCPCallOutcome.NOT_SENT,
                MCPCallOutcome.NEEDS_CONFIRMATION,
            )
            failed = self._failed(
                tool_name=tool_name,
                error=(
                    f"Tool '{tool_name}' is unavailable right now. The call was not sent, "
                    "so nothing was changed."
                    if not_sent
                    else f"Tool '{tool_name}' failed while running."
                ),
                error_type=type(exc).__name__,
            )
            if exc.outcome is MCPCallOutcome.NEEDS_CONFIRMATION:
                failed.execution_metadata[NEEDS_CONFIRMATION_KEY] = True
            elif not_sent:
                failed.execution_metadata[NOT_SENT_KEY] = True
                if exc.retry_at is not None:
                    failed.execution_metadata[RETRY_AT_KEY] = exc.retry_at.isoformat()
                if exc.reason is not None:
                    failed.execution_metadata[NOT_SENT_REASON_KEY] = exc.reason.value
            elif exc.outcome is MCPCallOutcome.FAILED:
                failed.execution_metadata[REFUSED_KEY] = True
            return failed

        except PermissionError as exc:
            # A gated tool's own check: this approval doesn't cover the call.
            logger.warning("Tool refused the call: tool=%s.", tool_name, exc_info=True)
            failed = self._failed(
                tool_name=tool_name,
                error=f"Tool '{tool_name}' failed while running.",
                error_type=type(exc).__name__,
            )
            failed.execution_metadata[REFUSED_KEY] = True
            return failed

        except Exception as exc:
            logger.exception(
                "Tool execution failed: tool=%s.",
                tool_name,
            )

            return self._failed(
                tool_name=tool_name,
                error=f"Tool '{tool_name}' failed while running.",
                error_type=type(exc).__name__,
            )

        return ToolResult(
            tool_name=tool_name,
            success=True,
            content=content,
            evidence=(
                ToolEvidence(
                    content=content,
                    source=self._SOURCE_BY_TOOL.get(tool_name),
                ),
            ),
            execution_metadata={},
            error=None,
        )

    def check_parameters(
        self,
        *,
        tool_name: str,
        parameters: dict[str, Any],
    ) -> ToolResult | None:
        """
        Validate a call's parameters without running the tool.

        Returns None when they are valid, or the same failed ToolResult
        execute() would return. Used before a gated call pauses for
        approval, so a human is only ever asked to approve a well-formed
        draft and the model gets the usual correction message otherwise.
        """

        tool = self._tool_registry.resolve(
            key=tool_name,
        )

        result = self._validate(tool=tool, tool_name=tool_name, parameters=parameters)

        return result if isinstance(result, ToolResult) else None

    def _validate(
        self,
        *,
        tool: Tool,
        tool_name: str,
        parameters: dict[str, Any],
    ) -> BaseModel | ToolResult:
        if tool.params_model is None:
            logger.warning(
                "Refused a call to a tool agents can't call: tool=%s.",
                tool_name,
            )

            failed = self._failed(
                tool_name=tool_name,
                error=f"Tool '{tool_name}' can't be called by an agent.",
                error_type="ToolNotCallable",
            )
            failed.execution_metadata[REFUSED_KEY] = True
            return failed

        try:
            params = tool.params_model.model_validate(parameters or {})

        except ValidationError as exc:
            logger.info(
                "Rejected tool parameters: tool=%s errors=%s.",
                tool_name,
                [(error["type"], error["loc"]) for error in exc.errors(include_input=False)],
            )

            failed = self._failed(
                tool_name=tool_name,
                error=_describe_invalid_parameters(
                    tool_name=tool_name, params_model=tool.params_model, error=exc
                ),
                error_type="InvalidParameters",
            )
            failed.execution_metadata[REFUSED_KEY] = True
            # The rejected parameter names (never values), for the
            # decision-rejection measurement (review M1).
            failed.execution_metadata["rejected_parameters"] = tuple(
                str(item["loc"][0]) for item in exc.errors(include_input=False) if item["loc"]
            )
            return failed

        return params

    @staticmethod
    def _failed(
        *,
        tool_name: str,
        error: str,
        error_type: str,
    ) -> ToolResult:
        return ToolResult(
            tool_name=tool_name,
            success=False,
            content="",
            evidence=(),
            execution_metadata={
                "error_type": error_type,
            },
            error=error,
        )


def _describe_invalid_parameters(
    *, tool_name: str, params_model: type[BaseModel], error: ValidationError
) -> str:
    """
    One short, model-readable sentence per problem: the field and the
    constraint it broke. Never includes the rejected value, and repeats a
    parameter name only if it looks like an identifier. Something in a list is
    named by its list, and a text in the wrong form by what the field takes.
    """

    problems: list[str] = []

    for item in error.errors(include_input=False, include_url=False):
        location = ".".join(str(part) for part in item["loc"] if isinstance(part, str))
        field = location if _PARAMETER_NAME.match(location) else "a parameter"
        error_type = item["type"]
        context = item.get("ctx") or {}

        if error_type == "extra_forbidden":
            problems.append(
                f"'{field}' is not a parameter of this tool"
                if field != "a parameter"
                else "an unknown parameter was passed"
            )
        elif error_type == "missing":
            problems.append(f"'{field}' is required")
        elif error_type == "literal_error":
            problems.append(
                f"'{field}' must be one of {context.get('expected', 'the allowed values')}"
            )
        elif error_type in _BOUND_MESSAGES:
            key, template = _BOUND_MESSAGES[error_type]
            problems.append(f"'{field}' " + template.format(context.get(key, "the allowed limit")))
        elif error_type.endswith(("_type", "_parsing")):
            problems.append(f"'{field}' has the wrong type")
        elif error_type == "string_pattern_mismatch" and field in params_model.model_fields:
            expected = params_model.model_fields[field].description
            problems.append(f"'{field}' is invalid. It takes: {expected}")
        else:
            problems.append(f"'{field}' is invalid")

    # Two wrong addresses in a list are one problem.
    problems = [problem.removesuffix(".") for problem in dict.fromkeys(problems)]
    return f"Invalid parameters for tool '{tool_name}': " + "; ".join(problems) + "."
