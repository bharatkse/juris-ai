# juris-authz

Who may do what in Juris-AI: one policy, [`policy.yaml`](src/juris_authz/policy.yaml),
and one engine, used by the API (`services/juris-api`) and the MCP gateway
(`services/mcp-gateway`). It imports neither, does no I/O beyond reading the
file, and asks no LLM.

```python
engine = PolicyEngine(load_policy())
engine.decide(AccessRequest(role="member", action="send", agent="legal",
                            tool="email_send", attributes={"messaging_tools": True, ...}))
# Decision(allowed=True, reason="allowed", rule_id="messaging-tools", unevaluated=())
```

## Rules

- A rule says what a role may do (`roles` + `actions`) or which tools an agent
  may use (`agents` + `tools`, optionally only for some `roles`). A tool call
  needs one of each: the role must hold the tool's action, and the agent must
  have the tool.
- No match, an unknown value or a missing attribute denies. A deny rule always
  wins, and denies too when its condition can't be evaluated.
- An `api_only` attribute is a fact only the API has, such as a feature flag.
  The gateway asks with `evaluates_api_only=False`: such a condition then
  neither allows nor denies, and the decision lists it in `unevaluated`, which
  the gateway logs. So the gateway allows everything the API allows, and its
  only extra calls depend on those conditions
  (`tests/test_policy_matrix.py`). The API always decides first.
- The file refuses to load with an unknown field, an undeclared role, agent,
  action, tool or attribute, or anything declared twice.

`policy.version` is a hash of the content. The API signs it into each gateway
token, and the gateway refuses another version, so deploy both after a change.

## Changing the policy

1. Edit `policy.yaml` and the expected table in `tests/test_policy_matrix.py`.
2. A new role, agent or tool must also exist in the code that uses it
   (`services/juris-api/tests/unit/wiring/test_access_policy.py` checks).
3. A tool behind the gateway needs its `mcp` name, which must match
   `services/mcp-gateway/src/mcp_gateway/registry/servers.yaml`; the gateway
   doesn't start otherwise.
4. `make authz-test`, then rebuild and deploy both services.

`case_law_search` stays available while `web_research` is off, and it also
sends its query to the public web.
