# Web client API audit

Snapshot of FastAPI `/api/v1` vs `clients/web`. Backend was not modified.
OpenAPI spec: `clients/web/openapi/openapi.json`, generated from the backend by
`make openapi-dump` (types: `make web-api-types`; `make web-ci` fails when
either drifts from the backend).

## A. Hardcoded / fake UI (before → after)

| File | Line (before) | What it faked | After |
|---|---|---|---|
| `features/settings/components/settings-content.tsx` | Usage card `20 / minute`, `200,000 / day` | Invented quotas; API had no usage endpoint | Removed. Now `/settings/usage` reads `GET /me/usage` |
| Same | Document library card | UI with no library/ingestion API | Removed. Hidden behind `documentLibrary` (off) |
| `features/conversations/api.ts` | `GET .../events` | Wrong path | `GET .../messages` |
| `app/api/auth/me/route.ts` | `GET /auth/me` | Route does not exist | JWT `sub` → `GET /users/{id}` |
| `features/conversations/api.ts` | `PATCH` title | Schema exists; **no PATCH route** | Hidden behind `conversationRename` (off) |
| `features/chat/files.ts` | 20 MB, HTML | API: 10 MB, pdf/docx/txt/md | Aligned with backend limits |
| `features/approvals/components/approval-card.tsx` | Approve/Reject only, leftover `gold-600` | No payload, no `edit`, no resume | Payload JSON, Edit, resume retry |
| `features/chat/starters.ts` | Starter prompts | Copy, not API data | Moved to `src/constants/copy.ts` |
| `config/server.ts` | Default `http://127.0.0.1:8001/api/v1` | Dev fallback | Zod-validated server env; default kept for local only |
| `components/{chat,settings,citations,approvals}/*` | Duplicate gold-token copies of feature modules | Dead duplicates | Deleted |

No fake conversation/document arrays, `lorem ipsum`, or `Math.random` data were found in `src/features`.

## B. Endpoint inventory

Auth: JWT bearer (except register, login, health, root). Roles are DB-backed on the server; `GET /capabilities` tells the client what the deployment and the user's role allow. There is no role management API.

| method | path | purpose | auth | request | response | stream | web used | UI |
|---|---|---|---|---|---|---|---|---|
| GET | `/` | Root ping | public | — | envelope | no | no | no (not needed) |
| GET | `/health` | Liveness | public | — | `{status,service,version,environment}` | no | yes (settings) | Settings → Service |
| POST | `/auth/login` | OAuth2 password form | public | form username/password | tokens (unwrapped) | no | yes | Login |
| POST | `/auth/logout` | Invalidate refresh | user | `{refresh_token}` | ok | no | yes (BFF) | Log out |
| POST | `/auth/access-token` | Refresh | public | `{refresh_token}` | tokens | no | yes (BFF) | transparent |
| POST | `/users` | Register | public | RegisterNewUserRequest | UserResponse | no | yes | Register |
| GET | `/users/{id}` | Profile (self only) | self | — | UserResponse | no | yes (`/api/auth/me`) | Settings profile |
| PATCH | `/users/{id}` | Update profile | self | UpdateUserProfileRequest | UserResponse | no | yes | Profile form |
| POST | `/conversations` | Create | user | `{title?}` | ConversationResponse | no | yes | Sidebar new chat |
| GET | `/conversations` | List | user | offset/limit | Page | no | yes | Sidebar |
| GET | `/conversations/{id}` | Get | owner | — | ConversationResponse | no | yes | Thread header |
| GET | `/conversations/{id}/messages` | List messages | owner | offset/limit | Page of messages (citations/sources top-level) | no | yes | Thread |
| DELETE | `/conversations/{id}` | Archive | owner | — | 204 | no | yes | Archive confirm |
| PUT | `/conversations/{id}/memory` | Don’t-remember-this | owner | `{memory_disabled}` | ConversationResponse | no | yes | Thread toggle |
| POST | `/chat` | Sync chat | user | multipart message, conversation_id, files | ChatResponse | no | yes (flag) | Composer |
| POST | `/chat/stream` | SSE chat | user | same | SSE | **yes** | yes | Composer + list |
| GET | `/memory/settings` | Memory consent | user | — | `{enabled, consent_updated_at}` | no | yes | Settings + Memory |
| PUT | `/memory/settings` | Toggle memory (off deletes all) | user | `{enabled}` | settings | no | yes | Memory |
| GET | `/memory/items` | List memories | user | offset/limit | Page | no | yes | Memory |
| GET | `/memory/items/{id}` | One memory | user | — | MemoryItem | no | yes | Memory detail |
| DELETE | `/memory/items/{id}` | Delete one | user | — | 204 | no | yes | Memory |
| POST | `/memory/items` | Add a memory | user | `{content, kind?}` | MemoryItem (201, or 200 if you had it) | no | yes | Memory |
| PATCH | `/memory/items/{id}` | Edit a memory | user | `{content?, kind?}` | MemoryItem | no | yes | Memory |
| DELETE | `/memory/items` | Clear all | user | — | 204 | no | yes | Memory |
| POST | `/approvals/{id}` | Decide HITL | requester | `{decision, edited_payload?, decision_reason?}` | ApprovalResponse + resume_status, send_outcome, can_retry, usage_warning | no | yes | Approval card |
| POST | `/approvals/{id}/resume` | Retry resume | requester | none | ApprovalResponse + send_outcome, can_retry, usage_warning | no | yes | Approval card |
| GET | `/me/usage` | My daily/weekly meters, today's questions | user | — | MyTokenUsageResponse | no | yes | Usage page, composer warning/lock |
| GET | `/admin/settings/quota` | Usage limits per role and user | admin | — | QuotaSettingsResponse | no | yes | Usage page (admin) |
| PUT | `/admin/settings/quota` | Replace the usage limits | admin | UpdateQuotaSettingsRequest (with both versions) | QuotaSettingsResponse | no | yes | Usage page (admin) |
| GET | `/admin/usage/users` | Tokens per user in a window | admin | `quota_window`, `date?`, offset/limit | Page of UserTokenTotalResponse | no | yes | Usage page (admin) |
| POST | `/admin/usage/users/{user_id}/reset` | Zero a user's current window(s), audited | admin | `quota_window` = `daily`\|`weekly`\|`both` | QuotaResetResponse | no | yes | Usage page (admin): Reset usage |
| GET | `/admin/usage/queries/{request_id}` | One question's LLM calls | admin | offset/limit | Page of LLMCallTokenUsageResponse | no | no | — |
| GET | `/capabilities` | What this deployment allows the user | user | — | `{rag, routing_provider, answer_provider, memory, can_manage_settings, llm_user_overrides, llm_user_api_keys, llm_key_storage_configured}` | no | yes | Navigation, feature gating |
| GET | `/me/settings/llm` | My models per role, why a choice isn't used | user (403 while off) | — | UserLLMSettingsResponse | no | yes | Models |
| PUT | `/me/settings/llm/{role}` | Choose my model for a role | user | UpdateLLMRoleRequest | UserLLMSettingsResponse | no | yes | Models |
| DELETE | `/me/settings/llm/{role}` | Back to the default | user | `?version=` | UserLLMSettingsResponse | no | yes | Models |
| GET | `/me/settings/llm/providers` | My keys' status (last 4) | user (403 while off) | — | UserProviderKeyResponse[] | no | yes | Models |
| GET | `/me/settings/llm/credential-key` | Transport public key | user | — | CredentialKeyResponse | no | yes | Models (key form) |
| PUT | `/me/settings/llm/providers/{provider}/credential` | Set my key (encrypted) | user | `{kid, ciphertext_b64, version}` | UserProviderKeyResponse | no | yes | Models |
| DELETE | `/me/settings/llm/providers/{provider}/credential` | Remove my key | user | `?version=` | UserLLMSettingsResponse | no | yes | Models |
| POST | `/me/settings/llm/providers/{provider}/test` | Test the key my calls use | user | — | ProviderTestResponse | no | yes | Models |
| GET | `/admin/settings/llm` | Default models and choosable models | admin | — | LLMSettingsResponse | no | yes | Models (admin) |
| PUT | `/admin/settings/llm` | Change a default model | admin | `{routing?, query?}` with versions | LLMSettingsResponse | no | yes | Models (admin) |
| GET | `/admin/settings/llm/providers` | Shared keys' status (last 4) | admin | — | ProviderCredentialResponse[] | no | yes | Models (admin) |
| GET | `/admin/settings/llm/credential-key` | Transport public key | admin | — | CredentialKeyResponse | no | yes | Models (key form) |
| PUT | `/admin/settings/llm/providers/{provider}/credential` | Set a shared key (encrypted) | admin | `{kid, ciphertext_b64, version}` | ProviderCredentialResponse | no | yes | Models (admin) |
| DELETE | `/admin/settings/llm/providers/{provider}/credential` | Remove a shared key | admin | `?version=` | ProviderCredentialResponse | no | yes | Models (admin) |
| POST | `/admin/settings/llm/providers/{provider}/test` | Test a shared key | admin | — | ProviderTestResponse | no | yes | Models (admin) |
| GET | `/admin/settings/llm/user-keys` | Users' keys (whose, provider, last 4) | admin | offset/limit | UserProviderKeyPage | no | yes | Models (admin) |
| DELETE | `/admin/settings/llm/user-keys/{user_id}/{provider}` | Revoke a user's key | admin | — | RevokedUserKeyResponse | no | yes | Models (admin) |
| GET | `/admin/settings` | List runtime settings | admin (`manage_settings`) | — | SystemSettingResponse[] | no | yes | System settings |
| GET | `/admin/settings/{key}` | One setting | admin | — | SystemSettingResponse | no | yes | System settings |
| PATCH | `/admin/settings/{key}` | Change a setting | admin | `{value, version}` | SystemSettingResponse | no | yes | System settings, Models (`llm.user_*`) |
| DELETE | `/admin/settings/{key}` | Reset to env/default | admin | `?version=` | SystemSettingResponse | no | yes | System settings |
| POST | `/admin/settings/test-local-llm` | Probe the local LLM | admin | TestLocalLLMRequest | TestLocalLLMResponse | no | yes | System settings |

**Not in FastAPI (no UI invented):** document library, ingestion status, RAG search, agents/plans list, GET `/approvals/{id}`, GET `/auth/me`, PATCH conversation title, role management, tools/MCP admin, Grafana.

## C. Gap analysis

### Endpoints with no UI (before) → after

| Endpoint | After |
|---|---|
| GET `/health` | Settings service card |
| PUT `/conversations/{id}/memory` | Header toggle |
| GET/PUT `/memory/settings`, GET/POST/DELETE `/memory/items`, PATCH `/memory/items/{id}` | `/app/memory` |
| GET `/memory/items/{id}` | Detail in list (same page) |
| POST `/approvals/{id}` `edit` + `edited_payload` | Approval card |
| POST `/approvals/{id}/resume` | Retry on card |

### UI with no endpoint (hidden, not faked)

| UI | Flag | Why |
|---|---|---|
| Conversation rename | `NEXT_PUBLIC_FEATURE_CONVERSATION_RENAME` | `UpdateConversationRequest` unused; no PATCH route |
| Document library / ingestion | `documentLibrary` always off | Uploads only on `POST /chat` |
| Agent/plan browser, RAG search, admin | off | No routes |

### Client vs schema mismatches (fixed in client)

| Client (before) | Backend | Fix |
|---|---|---|
| `/conversations/{id}/events` | `/messages` | Path + map `citations`/`sources` into metadata |
| `/auth/me` | none; JWT `sub` is user id | BFF `GET /users/{sub}` |
| `Conversation` missing `memory_disabled` | field on ConversationResponse | Type + toggle |
| File 20MB + HTML | 10MB, pdf/docx/txt/md | `files.ts` |
| Approval approve/reject only | `edit` + `edited_payload` | Card + API |
| Hand-written types only | OpenAPI | `src/types/api.ts` aliases the generated schemas (`make openapi-dump` + `make web-api-types`) |

### Backend issues / recommendations (do not workaround)

1. **No GET `/auth/me`.** Client must decode JWT `sub`. Prefer a real `/auth/me`.
2. **`UpdateConversationRequest` has no route.** Rename cannot be implemented honestly.
3. **No GET `/approvals/{id}`.** Pending payload is whatever landed on the assistant message metadata. Orchestrator `action` is not persisted on messages — user may approve without seeing the exact tool JSON.
4. **Approval POST response has no `resumed_event`.** Resume continues the graph; the client must refetch messages.
5. ~~**No usage API.**~~ Served now: `GET /me/usage`, the admin quota and per-user usage routes, and `usage_warning` on chat and approval responses.
6. **No document library / ingestion job API.** Chat multipart is the only upload path.
7. **Login tokens are unwrapped** (not `ApiResponse`) while other routes are enveloped.
8. **Health `environment` / `APP_NAME`** are fine for ops; do not treat as a feature-flag API.
9. **Role management is server-only.** `GET /capabilities` lets the UI hide what the user can't do (`can_manage_settings`, RAG, memory, their own models and keys); roles can't be viewed or changed from the client.
10. **Root GET `/` vs `/health` duplication.**
