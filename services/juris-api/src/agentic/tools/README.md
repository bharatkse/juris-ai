# Juris-AI Tools

Verified against the code on 2026-09-23.

## What's here

Seven tools. Each subclasses `Tool` (`tools/base.py`) and exposes
`async execute(**kwargs) -> str`. An agent can only call a tool that the
access policy (`packages/authz`) allows it for this user.

Each agent-callable tool declares a `params_model` (a `ToolParams`
pydantic model, unknown parameters rejected). That one schema is:
- rendered into the agent's prompt, with the tool's name and
  description, for every tool the agent's policy allows
  (`ToolRegistry.describe()`, "Available tools");
- used by `ToolExecutionService` to validate and bound every call before
  the tool runs;
- the source of the short error the model gets back when a call is
  rejected: field names and constraints only, never the rejected values
  or the exception text (the full exception is logged).

A tool with no `params_model` (`parser`) is server-side only: it is in
no prompt and `ToolExecutionService` refuses to run it for an agent.

| Tool (`name`) | Module | Backing | Access scoping | Default policy |
|---|---|---|---|---|
| `retriever` | `tools/retrieval.py` | `HybridRetriever` (pgvector + keyword, RRF, cross-encoder rerank) | None needed: the index holds only the shared legal corpus loaded by offline ingestion; user files are never indexed | legal, contract |
| `case_law_search` | `tools/search_engine/case_law_search.py` | `KnowledgeSourceRepository` search (shared corpus) + `WebResearchTool` | Shared corpus / **public web, also while `web_research` is off** | legal |
| `web_research` | `tools/search_engine/web_research.py` | Self-hosted **SearXNG** (`SearxngClient`) + `ContentFetcher` (httpx + trafilatura) | Public web | legal, only with `ENABLE_WEB_RESEARCH_FOR_LEGAL` |
| `library_lookup` | `tools/library/file_lookup.py` (`LibraryLookupTool`) | `LibraryRepository` via a session factory | Per-user: reads `allowed_library_ids` from the request context at execute-time; fails closed if it was never resolved | contract |
| `parser` | `tools/library/parser.py` | PDF/DOCX/text/Markdown parsing in a worker thread | Server-side only: the Executor parses files attached to a chat message into the agent's starting context (`execution/attachments.py`) | none (not agent-callable) |
| `email` | `tools/messaging/email.py` (`EmailTool`) | Gmail via MCP (`search_messages`), read only | — | none by default (`ENABLE_MESSAGING_TOOLS`) |
| `email_send` | `tools/messaging/email.py` (`EmailSendTool`) | Gmail via MCP (`send_message`) | Gated: pauses for the user's approval; runs only with an approval token that covers the exact draft | none by default (`ENABLE_MESSAGING_TOOLS`) |
| `slack` | `tools/messaging/slack.py` (`SlackTool`) | Slack via MCP (`conversations_history`), read only | — | none by default (`ENABLE_MESSAGING_TOOLS`) |
| `slack_post` | `tools/messaging/slack.py` (`SlackPostTool`) | Slack via MCP (`chat_postMessage`) | Gated, as `email_send` | none by default (`ENABLE_MESSAGING_TOOLS`) |

Notes:
- **Messaging:** reading and sending are separate tools. Only the send
  tools are in `GATED_TOOLS`: an agent's call pauses, the proposed
  parameters are the draft the user approves or edits, and on approval
  `HitlResumeService` runs the tool with the approval id as its token.
  The tool sends only if `ApprovalRecordVerifier`
  (`application/authorization/approval_lifecycle/verifier.py`) accepts
  that token for the exact payload, once. The Gmail/Slack MCP servers
  are registered only when `MCP_GMAIL_SERVER_URL` / `MCP_SLACK_SERVER_URL`
  are set, or when `MCP_GATEWAY_ROUTES` sends them through the MCP gateway
  (`docs/configuration.md`, "MCP gateway"). A send whose result was
  never confirmed (`MCPOutcomeUnknownError`), through the gateway or
  directly, comes back marked
  `outcome_unknown`; the runtime ends the step and never retries it. After
  any other failure the agent carries on. Behind a gateway that is down, the
  tools are not offered and calls are refused. Recipients, channels and
  message text are never logged.
- A `BraveClient` exists in `adapters/clients/search_engine/brave.py`
  but isn't wired in; `web_research` uses SearXNG.

**Access scoping is never an `execute()` parameter.** Values that restrict
what an LLM can see (e.g. `allowed_library_ids`) come from the server-side
request context (`core/request_context.py`, set by
`api/dependencies/authorization.py:bind_library_acl`), so the model can't
set, omit or be prompt-injected into overriding them.

## Lifetime

`register_tools()` (`wiring/factories/tools.py`) runs **once at startup**;
every tool is a process-lifetime singleton registered in the
`ToolRegistry`. Per-request state never lives on a tool: DB access goes
through a session *factory* opened per call, and ACLs are read from the
request context at execute-time. The embedding model and reranker are
built once in `wiring/factories/rag.py` and shared through
`ClientContainer.hybrid_retriever`.

## Call path

```mermaid
sequenceDiagram
    participant RT as Agent runtime (agents/runtime/execution.py)
    participant PG as AgentPolicyGuard
    participant CS as AgentContinuationService
    participant TES as ToolExecutionService (tools/runtime/invocation.py)
    participant T as Tool
    participant RC as ToolResultConverter

    RT->>RT: LLM decision = TOOL_CALL(tool_name, parameters)
    RT->>PG: check_tool(agent policy)
    alt tool_name in GATED_TOOLS (email_send, slack_post)
        RT->>CS: action_type = SEND
        CS->>TES: check_parameters (a malformed draft is fed back, not sent for approval)
        CS->>CS: the same send already made this turn: the agent is told so, no approval
        CS->>CS: interrupt() -> approval (decided only by the requesting user);<br/>on approve/edit, HitlResumeService runs the tool with the approval token
    else any other tool
        CS->>TES: execute(tool_name, parameters) inside a LangGraph @task (replay-safe)
        TES->>TES: validate parameters against the tool's params_model
        TES->>T: registry.resolve(tool_name).execute(**validated parameters)
        T-->>TES: str
        TES-->>CS: ToolResult (a rejected or failed call: sanitized error)
    end
    CS->>RC: ToolResult -> RetrievedContentDTO
    CS->>RT: extend_reasoning_context(...) -> next reasoning iteration
```

The runtime makes **one TOOL_CALL decision per reasoning iteration**,
bounded by `AgentExecutionBudget` (`max_tool_calls=20`, `max_iterations=10`,
repeated-action and no-progress limits). Tool output re-enters the next
prompt through `BasePromptBuilder.build_context()`, as a USER-role
reference block wrapped in `<retrieved_context>` delimiters (never SYSTEM;
`agents/README.md`, "Prompt roles"); any delimiter tag
inside the tool output is escaped first, so it stays inside the wrapper.

## Untrusted content

`ContentFetcher`, `ParserTool` and `WebResearchTool` screen fetched pages,
uploaded files and page titles with `core.security.content_sanitizer.SecuritySanitizer`
prompt-injection patterns, and replace a match with a "content withheld"
marker.

`ContentFetcher` uses a shared `httpx.AsyncClient` (8 s timeout, up to 5
concurrent fetches, 4,000 characters per page) that does not follow
redirects itself. `ContentFetcher._get()` follows at most 3 redirects and
validates every destination before requesting it (`_ensure_fetchable()`):
the scheme must be `http`/`https`, and every address the host resolves to
must be globally routable (loopback, private, link-local, reserved,
shared, unspecified and multicast addresses are refused; IPv4-mapped IPv6
is checked as IPv4). A refused destination yields a failed
`WebPageContent` with a generic error and no request to that address.

```mermaid
flowchart TD
    R["search result URL"] --> V{"_ensure_fetchable(url)<br/>http(s)? all resolved IPs public?"}
    V -->|no| B["WebPageContent(fetch_succeeded=False,<br/>error='Blocked: destination is not allowed.')"]
    V -->|yes| G["client.get(url)<br/>(follow_redirects=False)"]
    G --> RD{"redirect with Location?"}
    RD -->|"yes (≤ 3 hops)"| N["url = urljoin(current, Location)"]
    N --> V
    RD -->|"more than 3 hops"| F["TooManyRedirects → failed WebPageContent"]
    RD -->|no| X["raise_for_status → trafilatura.extract<br/>→ SecuritySanitizer scan → truncate to 4,000 chars"]
```

---

Known architecture and security gaps are tracked privately by the maintainers.
