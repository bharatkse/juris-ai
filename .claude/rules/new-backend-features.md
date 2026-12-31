---
paths:
  - "services/juris-api/src/**"
---

# Before building a new backend feature

Reuse the existing pattern; don't add a second one. Read the layer's own docs first.

- **Auth**: every route takes `Depends(get_current_user)`; a public route must be added to
  `PUBLIC_ROUTES` in `tests/unit/api/v1/test_routes.py`. Check the owner in the service before any
  lookup (403, without revealing that the object exists), e.g.
  `ConversationService.get_or_raise(..., user_id=)`.
- **Permissions**: user capabilities and agent tool access both come from `packages/authz`
  `policy.yaml`, asked through `RBACService`. No parallel checks. A tool with side effects goes in
  `GATED_TOOLS` and is checked by `ApprovalRecordVerifier`.
- **Responses**: wrap in `ApiResponse`, declare `response_model=ApiResponseModel[T]`, and add a
  golden in `tests/unit/api/contract/`. Lists return `Page[Item]` with
  `offset: int = Query(default=0, ge=0)` and `limit: int = Query(default=20, ge=1, le=MAX_PAGE_SIZE)`,
  as in `conversations.py`. Don't use `PaginationParams`.
- **Errors**: look in `core/exceptions/<area>.py` first. A new error is a class with its own
  `status_code` and an `error_code` named `<AREA>_<CONDITION>` (`APPROVAL_NOT_FOUND`), or an
  `ERROR_*` constant from `core/constants.py`. API and application code subclass the bases in
  `core/exceptions/httpx.py`, not their namesakes in `core/exceptions/domain.py`.
- **Settings**: never read env or the database in feature code; use
  `core.runtime_config.current_runtime_config()` or an injected callable. New flags go through
  `src/config/runtime_settings.py`. Paths that need RAG use the guards in `wiring/`, their tests
  `requires_rag`.
- **New table with a startup seeder**: migrate before saving the seeder, or the reloading dev API
  crashes on the missing table.
- **Docs**: `services/juris-api/docs/api.md` changes in the same diff.
