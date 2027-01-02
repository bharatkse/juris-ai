"""
Runtime tool composition.

Called ONCE at application startup (from composition.py, alongside
register_agents/create_planner) — not per-request. Every tool built
here is a process-lifetime singleton.

This is a correction from an earlier version of this file that took
a per-request `session: AsyncSession` and `allowed_library_ids`
directly — that only works if register_tools() itself runs per
request, which conflicts with composition.py calling it once at
startup. A bound AsyncSession shared across concurrent requests is
not safe (SQLAlchemy sessions aren't concurrency-safe), and a bound
ACL value would leak whichever request happened to be active at
construction time onto every later request.

Per-request values (DB session lifecycle, ACL) now live at the
call boundary instead: tools take a session FACTORY (opened fresh per
method call) and read allowed_library_ids from
core.request_context at execute()-time. See tools/library/
library_lookup.py and tools/retrieval.py for where that actually
happens.
"""

from __future__ import annotations

from adapters.persistence.sqlalchemy.session import session_factory
from agentic.tools.library.file_lookup import LibraryLookupTool
from agentic.tools.library.parser import ParserTool
from agentic.tools.messaging.base import ApprovalTokenVerifier
from agentic.tools.messaging.email import EmailSendTool
from agentic.tools.messaging.slack import SlackPostTool
from agentic.tools.retrieval import RetrieverTool
from agentic.tools.search_engine.case_law_search import CaseLawSearchTool
from agentic.tools.search_engine.web_research import WebResearchTool
from wiring.containers import ClientContainer, RegistryContainer


def register_tools(
    *,
    clients: ClientContainer,
    registries: RegistryContainer,
    approval_service: ApprovalTokenVerifier,
) -> None:
    library_lookup = LibraryLookupTool(session_factory=session_factory)
    parser = ParserTool()

    # Always registered; ToolRegistry hides it while rag.enabled is off
    # (wiring/factories/registries.py), so the model never sees its schema.
    retriever = RetrieverTool(hybrid_retriever=clients.hybrid_retriever)

    web_research = WebResearchTool(
        searxng_client=clients.searxng_client,
        content_fetcher=clients.content_fetcher,
    )

    case_law_search = CaseLawSearchTool(
        web_research_tool=web_research,
        session_factory=session_factory,
    )

    # Gated: they run only with a verified approval token
    # (tools/messaging/base.py).
    email_send = EmailSendTool(
        mcp_registry=clients.mcp_registry,
        approval_service=approval_service,
    )
    slack_post = SlackPostTool(
        mcp_registry=clients.mcp_registry,
        approval_service=approval_service,
    )

    for tool in (
        library_lookup,
        parser,
        retriever,
        web_research,
        case_law_search,
        email_send,
        slack_post,
    ):
        registries.tool_registry.register(component=tool)
