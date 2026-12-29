# src/agentic/policy/ — Per-Agent Tool and Delegation Policy

Verified against the code on 2026-09-28. This is agent-level least
privilege ("which tools may agent X call"). User-level authorization
(RBAC, capability analysis, approvals) is separate, in
`application/authorization/`.

## Components

| File | Class | Role |
|---|---|---|
| `schemas.py` | `AgentPolicy(agent_id, allowed_tools, allowed_agents, allow_delegation, require_citations)`, `PolicyCheckResult` | Immutable policy + allow/deny result |
| `agent_policy.py` | `AccessPolicyProvider` | Production provider: asks the access policy (`packages/authz`) which tools the agent may use for the user of the current request; an unknown agent → `AgentPolicyNotFoundError` |
| `agent_policy.py` | `StaticAgentPolicyProvider` | In-memory provider (not wired in production) |
| `guard.py` | `AgentPolicyGuard` | `check_tool()`, `check_delegation()`, `check_citations()` |
| `tool_permission.py` | `ToolPermissionGuard` | `tool_name in policy.allowed_tools` |

The rules are in [`policy.yaml`](../../../../../packages/authz/src/juris_authz/policy.yaml):
`legal` → `retriever`, `case_law_search` (+ `web_research` with
`ENABLE_WEB_RESEARCH_FOR_LEGAL`); `contract` → `retriever`, `library_lookup`;
both → the messaging tools with `ENABLE_MESSAGING_TOOLS`. A tool whose action the
user's role lacks is left out: a `reader` gets no send tool. The agent's prompt
lists exactly these tools (the ones that are registered and
agent-callable) with their parameter schemas.

## Flow

```mermaid
sequenceDiagram
    autonumber
    participant AE as AgentExecution.start()
    participant P as AccessPolicyProvider
    participant H as AgentExecutionHandle
    participant C as AgentContinuationService
    participant G as AgentPolicyGuard

    AE->>P: get_policy(agent_id)
    P-->>AE: AgentPolicy (allowed_tools for this agent, role and flags)
    H->>G: check_tool(policy, tool_name) on every LLM-proposed TOOL_CALL
    G-->>H: denied → the model is told which tools it may use and asked again<br/>(once, by default); then FAILED_POLICY
    C->>G: check_tool(policy, "retriever") before the forced corrective retrieval
    H->>G: check_delegation(policy, target) on DELEGATE
```

---

Known architecture and security gaps are tracked privately by the maintainers.
