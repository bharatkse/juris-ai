from __future__ import annotations

from pydantic import Field

from config.base import BaseAppSettings


class AgentPolicySettings(BaseAppSettings):
    """
    Feature flags gating what DEFAULT_AGENT_POLICIES grants by default,
    and the plan size limit.

    Kept separate from the seed data itself (wiring/factories/
    agent_policies.py) so a capability can be toggled via env var
    without editing/redeploying the seed module.
    """

    # web_research was only wired into the live graph-execution path
    # this session (previously dead code behind an always-crashing
    # policy resolution) -- it has no production track record yet.
    # Default OFF for the legal agent until it's been observed under
    # real traffic; flip to True (or grant per-agent directly in
    # DEFAULT_AGENT_POLICIES) once it has.
    ENABLE_WEB_RESEARCH_FOR_LEGAL: bool = False

    # Grants the messaging tools (email, slack to read; email_send,
    # slack_post to send) to the legal and contract agents. Default OFF:
    # sending is a different class of capability from research, needs
    # the Gmail/Slack MCP servers configured (config/llm.py), and every
    # send still pauses for the user's own approval (GATED_TOOLS).
    ENABLE_MESSAGING_TOOLS: bool = False

    # Most steps one execution plan may have (review A7). Each step is a
    # full agent turn, so this bounds one request's LLM calls. A plan over
    # the limit isn't run; the user is asked to split the request.
    # Default: agentic/planning/validator.py::DEFAULT_MAX_PLAN_STEPS.
    PLAN_MAX_STEPS: int = Field(default=6, ge=1)

    # Wall-clock limit for one chat turn, end to end: summarization,
    # planning, execution, validation, guardrails (core.deadline, opened
    # by AIOrchestrator). Runtime setting turn.deadline_s. Unset (the
    # default): the longest turn_deadline_s of the providers the turn uses
    # (LLM_PROVIDERS: local 300 s, hosted 90 s); set, it overrides every
    # provider. The graph's own 300 s timeout (ExecutionTimeoutPolicy) caps
    # either, and still bounds a HITL resume, which runs outside a chat turn.
    TURN_DEADLINE_S: float | None = Field(default=None, ge=10, le=300)

    # Seconds of the turn deadline planning may not use: the local
    # planner call is cut off early enough to leave this much for the
    # failover plan and the answer (runtime setting turn.answer_reserve_s).
    # Measured 2026-12-06 on the CPU dev host: a warm answer path
    # (seed retrieval, coverage, one Groq call, answer checks,
    # guardrails) takes 2-5 s, a Groq plan ~1.5 s; 15 s leaves room for
    # one 429 retry.
    TURN_ANSWER_RESERVE_S: float = Field(default=15.0, ge=0, le=120)

    # How long a claimed HITL resume may go without progress before a retry
    # may claim it again (application/services/hitl_resume.py). A worker that
    # stopped mid-resume leaves its action EXECUTING; until this has passed
    # the resume may still be running in another worker. Longer than a whole
    # resume can take (the 300 s graph timeout plus the send). Only a resume
    # that has nothing left to send can be taken over: a rejection, or a send
    # whose result is stored.
    HITL_RESUME_STALE_SECONDS: float = Field(default=600.0, gt=0)

    # How long after the decision an approved message that was never sent may
    # still be sent by a retry. Later, the user has to ask again.
    HITL_SEND_WINDOW_HOURS: float = Field(default=24.0, gt=0)
