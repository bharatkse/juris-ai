# Add an RBAC policy rule

Rule: $ARGUMENTS

Roles and agents share one policy, `packages/authz` `policy.yaml`. See `packages/authz/README.md`.

## A. The rule

1. If a new `ActionTypeEnum` is required, add it in `core/enums.py`.
2. `packages/authz` `policy.yaml`: a rule for roles (`roles` + `actions`) or for agents (`agents` + `tools`). A tool call needs both.
3. If request-time should see the capability, add `CAPABILITY_EXAMPLES` (today only `SEND` is classified; otherwise `check_intent` never sees it).
4. Tests: `packages/authz/tests/test_policy_matrix.py`; `tests/unit/application/authorization/rbac/test_resolver.py`; `tests/unit/wiring/test_access_policy.py`.
5. Deploy the API and the MCP gateway together.

## B. Enforcement

`RBACService` (`check_intent`, `check_action`) and `AgentPolicyGuard.check_tool()` ask the policy. Gated sends still need `GATED_TOOLS` + `ApprovalLifecyclePolicy` (`SEND`).

## C. Approval

`ApprovalLifecyclePolicy._APPROVAL_REQUIRED_ACTIONS` is `SEND` only. Changing that is a product/security change; `ApprovalRecordVerifier` must still match payload.

Output a diff plan covering A–C as applicable, then implement if the user asked to apply.
