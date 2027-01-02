# API Reference

---

## API Endpoints

**Base URL:** `http://localhost:8001/api/v1`

**Interactive Documentation:** `http://localhost:8001/docs`

**Authentication:** endpoints marked as requiring a bearer token expect
`Authorization: Bearer <access_token>`, using the token returned by
[`POST /auth/login`](#authentication). A missing, invalid or expired
token returns `401`; an inactive account returns `403`.

**Responses and OpenAPI:** every route publishes its response schema. A
JSON response is the envelope `{success, data, error, metadata, message}`
with `data` typed per route; `POST /auth/login` returns its tokens
unwrapped, and a `204` carries no body. Fields whose value is `null` are
left out of JSON responses, so the schema marks nullable fields as not
required (`/chat/stream` events keep their `null`s). Deprecated fields are
marked `deprecated`. `operationId` is the route function's name.

`make openapi-dump` writes the spec, built in process with no server or
database, to `clients/web/openapi/openapi.json`, with paths relative to
`/api/v1`. The web client's types are generated from it
(`make web-api-types`), and `make web-ci` fails when either file is out of
date.

---

### Root

Served at the application root, outside the `/api/v1` base URL. No
authentication.

| Method | Endpoint                       | Description                              |
| :----: | ------------------------------ | ---------------------------------------- |
| `GET`  | `/` (`http://localhost:8001/`) | Application name, version and entry points |

```json
{
  "success": true,
  "data": {
    "name": "Juris AI",
    "version": "0.1.0",
    "environment": "development",
    "docs": "/docs",
    "health": "/api/v1/health"
  },
  "metadata": {
    "timestamp": "2026-09-23T15:09:42.904434Z"
  }
}
```

`docs` is `null` when interactive documentation is disabled.

---

### Health

| Method | Endpoint  | Description                     |
| :----: | --------- | ------------------------------- |
| `GET`  | `/health` | Check application health status |

While `MCP_GATEWAY_ENABLED` is on, `data.mcp_gateway` gives the state of each
MCP server called through the gateway, e.g. `{"gmail": "ready"}`: `ready`,
`unavailable`, `policy_mismatch` or `refused` (`configuration.md`, "MCP gateway"). None of them
changes `status` or the HTTP status.

---

### MCP gateway keys

| Method | Endpoint                 | Description                                     |
| :----: | ------------------------ | ----------------------------------------------- |
| `GET`  | `/.well-known/jwks.json` | Public keys of the tokens sent to the MCP gateway |

No authentication, and a bare JWK Set (RFC 7517) instead of the usual response
envelope: the gateway's JWT check expects that shape. It lists the signing key
and, during a rotation, the secondary one. `{"keys": []}` while
`MCP_GATEWAY_ENABLED` is off.

---

### Authentication

| Method | Endpoint             | Description                                  | Bearer token |
| :----: | -------------------- | -------------------------------------------- | :----------: |
| `POST` | `/auth/login`        | Exchange email and password for an access and a refresh token |      ❌      |
| `POST` | `/auth/access-token` | Exchange a refresh token for a new access and refresh token   |      ❌      |
| `POST` | `/auth/logout`       | Log out the current client, revoking its refresh token        |      ✅      |

#### Login

Form-encoded (`application/x-www-form-urlencoded`, OAuth2 password form):
`username` (the account's email) and `password`, both required.

```bash
curl -X POST "http://localhost:8001/api/v1/auth/login" \
  -d "username=user@example.com" \
  -d "password=<password>"
```

Returns the token object directly (not wrapped in the `success`/`data`
envelope):

```json
{
  "access_token": "<JWT>",
  "token_type": "bearer",
  "expires_in": 3600,
  "refresh_token": "<JWT>",
  "refresh_expires_in": 604800
}
```

`expires_in` is in seconds (default 60 minutes). `refresh_expires_in` is
the refresh token's lifetime in seconds (`REFRESH_TOKEN_TTL`, default 7
days). Each login starts a new token *family* (one per signed-in client). Status codes: `200`
authenticated; `401` `UNAUTHORIZED` invalid email or password (message
"Invalid email or password"); `403` `FORBIDDEN` inactive account; `422`
`VALIDATION_ERROR` missing form field.

#### Access Token (refresh)

JSON body `{"refresh_token": "<JWT>"}`. The token must be a refresh token
issued by this API (an access token is refused, and a refresh token is
never accepted as a bearer token) for an active user. The response is the
standard envelope with `data` shaped like the login response: a new access
token **and a new refresh token**.

Refresh tokens rotate: each one can be exchanged once, and the client must
keep the new one.

- Presenting an already-exchanged token again within 10 seconds of its
  exchange returns the same new pair again, without changing anything
  (parallel requests from one client).
- Presenting it later is treated as reuse of a stolen token: every token
  of that login's family is revoked, the call returns `401`, and that
  client has to sign in again. The user's other logins are unaffected.

Status codes: `200`; `401` invalid, expired, revoked, reused or
non-refresh token, or an unavailable user (`UNAUTHORIZED`, with the message
"Invalid refresh token", "Invalid token type", "Refresh token reuse
detected" or "User is not available"); `422` `VALIDATION_ERROR` missing
`refresh_token`.

#### Logout

Optional JSON body `{"refresh_token": "<JWT>"}`: that refresh token is
revoked, so it can't be exchanged again. A token that is invalid, expired
or belongs to another user is ignored; logout always succeeds. Returns
`{"success": true, "data": {"message": "Successfully logged out"}, "message": "Logout successful.", ...}`.
Access tokens are stateless JWTs and are not revoked server-side: the
client discards its token, which otherwise remains valid until it
expires.

---

### Users

| Method  | Endpoint           | Description           |
| :-----: | ------------------ | --------------------- |
| `POST`  | `/users`           | Create a new user     |
|  `GET`  | `/users/{user_id}` | Retrieve user details |
| `PATCH` | `/users/{user_id}` | Update user profile   |

`POST /users` (registration) needs no authentication and returns `201`.
`GET` and `PATCH /users/{user_id}` need a bearer access token (`401`
without one) and act only on the caller's own profile: any other
`user_id` returns `403 FORBIDDEN`, whether or not that user exists.

#### User ID Format

```text
user_<32-character hexadecimal UUID>

Example:
user_f2b2d0f2e6ea4db39e23d8a24b61c74d
```

---

### Conversations

Requires a bearer token. Every route acts only on the caller's own
conversations.

|  Method  | Endpoint                                  | Description                                                  |
| :------: | ------------------------------------------ | -------------------------------------------------------------- |
|  `POST`  | `/conversations`                          | Create a new conversation (`201`)                              |
|  `GET`   | `/conversations`                          | List the caller's conversations (paginated)                    |
|  `GET`   | `/conversations/{conversation_id}`        | Retrieve a conversation                                        |
|  `GET`   | `/conversations/{conversation_id}/messages` | List the conversation's stored messages, oldest first (paginated) |
| `DELETE` | `/conversations/{conversation_id}`        | [Delete a conversation](#deleting-a-conversation) (`204`, or `200` when a message may have gone out) |
|  `PUT`   | `/conversations/{conversation_id}/memory` | Turn "don't remember this" on or off for this conversation (see [Memory](#memory)) |

#### Conversation ID Format

```text
conv_<32-character hexadecimal UUID>

Example:
conv_0c72a842cf344d52a3dc0a0b9894d7a2
```

#### Message ID Format

```text
msg_<32-character hexadecimal UUID>

Example:
msg_3f1c0d8e2b8a4a57b0c2a1e9d4f6b7c8
```

Messages saved before the table was renamed keep their `evnt_...` IDs.
Both prefixes are accepted wherever a message ID is read.

#### List Conversations

Query parameters: `offset` (integer, default `0`, at least `0`) and
`limit` (integer, default `20`, `1` to `100`); a value outside these
bounds, or a non-integer, returns `422`.

```json
{
  "success": true,
  "data": {
    "items": [
      {
        "id": "conv_8d097a58c1c9440e981312e7b58d7f61",
        "user_id": "user_ad2eda45ada34138a42af245e7d05af9",
        "title": "Doc check",
        "is_active": true,
        "memory_disabled": false,
        "created_at": "2026-09-23T15:09:42.834255Z",
        "updated_at": "2026-09-23T15:09:42.834257Z"
      }
    ],
    "pagination": {
      "total": 1,
      "offset": 0,
      "limit": 20,
      "has_more": false
    }
  },
  "metadata": {
    "timestamp": "2026-09-23T15:09:42.853182Z"
  }
}
```

#### Deleting a conversation

`DELETE /conversations/{conversation_id}` hides the conversation at once. In
the same transaction, every approval that sent nothing becomes `cancelled`,
for good. Turns that are still running are stopped: the request that started
one ends with `409` `CONVERSATION_DELETED` (an `error` event on
`/chat/stream`), and nothing of it is saved. The saved agent state of its
turns is deleted once they have ended. The messages stay stored, unreachable
through the API, until the conversation is
[deleted for good](configuration.md#deleting-conversations-for-good), 30 days
later by default. Memories saved from it are kept.

`204` with no body, unless an approved message is still being sent or nobody
knows whether it went out. Then `200`, and the message is never sent again:

```json
{
  "success": true,
  "data": {
    "unconfirmed_sends": [
      {
        "approval_id": "appr_474554ac1f5d410aaf7ca7da84a9f9a5",
        "tool_name": "email_send",
        "send_outcome": "unknown"
      }
    ]
  }
}
```

`send_outcome` is `sending` or `unknown`. Tell the user to check whether the
message arrived; its recipient and text are not in the response.

#### Conversation Messages

`GET /conversations/{conversation_id}/messages` returns the messages
stored in a conversation, oldest first: each user message and each
assistant answer, including an answer saved after an approval was
decided (see [Approvals](#approvals)).

Query parameters: `offset` (integer, default `0`, at least `0`) and
`limit` (integer, default `20`, `1` to `100`); a value outside these
returns `422`. The same ownership check as
`GET /conversations/{conversation_id}` applies: another user's
conversation returns `404`, and a deleted one fails the same way it
does there.

Each item:

| Field             | Description |
| ----------------- | ----------- |
| `id`              | Message ID (`msg_...`, or `evnt_...` for an older message; see [Message ID Format](#message-id-format)) |
| `conversation_id` | The conversation |
| `parent_message_id` | The user message an answer replies to. An answer saved after an approval points to the same user message as the reply that asked for the approval. Absent for a user message |
| `parent_event_id` | **Deprecated:** the same value as `parent_message_id`, kept for older clients |
| `role`            | `user` or `assistant` |
| `status`          | `complete` for every user message and every finished answer. `incomplete` for an answer whose text stopped before it was finished, also after one rewrite: its `content` is what there is, and clients should say so. With `chat.turn_lifecycle` on, an answer is `streaming` while its turn runs, `failed` when the turn ended with an error and `cancelled` when the client left before it was saved |
| `error_code`      | Why a `failed` or `cancelled` answer has no content: the error code the request ended with (for example `PLANNING_TIMEOUT`), or `CLIENT_DISCONNECTED`. Absent otherwise |
| `content`         | The message text |
| `metadata`        | What was stored with the message: `{}` for a user message. An answer carries the turn's `agents`, `workflow`, `termination_reason`, `groundedness`, `relevance`, `answer_basis` (`library`, `general_knowledge` or `tool_evidence`) and `answered` (`false` for a turn that produced no answer), and `intent` (`drafting` for a drafted document: show "Review with a lawyer before use"), `completeness` (`incomplete`, or `list_may_be_short` when the answer may miss items of a list in its sources; absent otherwise) and `generations` (per agent answer: `agent`, `provider`, `model`, `finish_reason` and `cut_off_signals`), plus `approval` when it asked for one and `guardrail` when a guardrail acted. An answer saved after an approval carries `resumed_agent_action_id` instead, plus `completeness`, `generations`, `approval` if it asked for another one, and `send_reported: true` if it starts with the [fixed sentence](#approvals) about the message sent |
| `answer_basis`    | For an answer: `metadata.answer_basis` as a typed field (`library`, `general_knowledge` or `tool_evidence`). `general_knowledge` means nothing in the library covered the question (or document search is off), so the answer has no citations; its `content` carries no label for it, and clients show one. Absent for a user message and for an answer that was not gated |
| `citations`       | Citations stored with an answer (same shape as in the chat response); `[]` when none |
| `sources`         | Sources stored with an answer (same shape as in the chat response); `[]` when none |
| `created_at`      | When the message was saved |

As in every response, a field with no value is left out rather than sent
as `null`.

With the runtime setting `chat.turn_lifecycle` on (off by default; see
[`configuration.md`](configuration.md)), every turn is saved when it starts,
so the list also holds turns that didn't produce an answer: a user message
followed by an assistant message with `status` `failed` or `cancelled`,
empty `content` and an `error_code`, or `streaming` while the turn is still
running. Don't assume each user message is followed by a finished answer.
Those turns are not sent back to the model as conversation history. With
the setting off, only turns with an answer are saved, and every `status` is
`complete` or `incomplete`. An `incomplete` answer is sent back to the model as
history like a `complete` one.

```json
{
  "success": true,
  "data": {
    "items": [
      {
        "id": "msg_3f1c0d8e2b8a4a57b0c2a1e9d4f6b7c8",
        "conversation_id": "conv_8d097a58c1c9440e981312e7b58d7f61",
        "role": "user",
        "status": "complete",
        "content": "What is an FIR?",
        "metadata": {},
        "citations": [],
        "sources": [],
        "created_at": "2026-09-29T10:02:11.402117Z"
      },
      {
        "id": "msg_9a4e2c7d1f0b4c3e8d5a6b7c8d9e0f1a",
        "conversation_id": "conv_8d097a58c1c9440e981312e7b58d7f61",
        "parent_message_id": "msg_3f1c0d8e2b8a4a57b0c2a1e9d4f6b7c8",
        "role": "assistant",
        "status": "complete",
        "content": "An FIR (First Information Report) is ...",
        "metadata": {
          "agents": ["legal"],
          "termination_reason": "completed"
        },
        "citations": [
          {
            "title": "Code of Criminal Procedure, 1973",
            "source": "retriever",
            "reference": "Section 154",
            "snippet": "Every information relating to the commission of a cognizable offence ..."
          }
        ],
        "sources": [],
        "created_at": "2026-09-29T10:02:15.918554Z",
        "parent_event_id": "msg_3f1c0d8e2b8a4a57b0c2a1e9d4f6b7c8"
      }
    ],
    "pagination": {
      "total": 2,
      "offset": 0,
      "limit": 20,
      "has_more": false
    }
  },
  "metadata": {
    "timestamp": "2026-09-29T10:04:02.117308Z"
  }
}
```

Messages don't carry token usage: it is recorded per LLM call (see
[Token usage](#token-usage)). The `approval` in the metadata of the message
that asked for it shows its state now, worked out when the messages are read:
`status`, `resume_status`, `send_outcome` and `can_retry` (see
[What happened to an approved send](#what-happened-to-an-approved-send)).

---

### Chat

Requires a bearer token. Both endpoints take `multipart/form-data`.
The caller's role must be one the access policy lets generate answers
(`reader`, `member` and `admin` are): otherwise `403` `CHAT_NOT_PERMITTED`,
before anything is stored or counted. The same applies to deciding an
[approval](#approvals) and retrying its resume, which carry a turn on.

| Method | Endpoint       | Description                                           |
| :----: | -------------- | ----------------------------------------------------- |
| `POST` | `/chat`        | Generate a complete AI response                       |
| `POST` | `/chat/stream` | Stream the AI response using Server-Sent Events (SSE) |

#### Chat Request

| Field           | Type                        | Required |
| --------------- | --------------------------- | :------: |
| conversation_id | Conversation ID             |    ✅    |
| message         | string                      |    ✅    |
| files           | file (repeat for several)   |    ❌    |

#### Chat Response

`POST /chat` returns `data`:

| Field               | Description |
| ------------------- | ----------- |
| `conversation_id`   | The conversation |
| `response`          | The answer: `content`, `citations`, `sources`, `usage`, `metadata` |
| `user_message`      | The saved user message, in the same shape as a [Conversation Messages](#conversation-messages) item |
| `assistant_message` | The saved answer, in the same shape |
| `user_event`        | **Deprecated:** use `user_message`. The pre-rename shape: `id`, `conversation_id`, `parent_event_id`, `role`, `content`, `event_metadata`, `created_at` (no `status`) |
| `assistant_event`   | **Deprecated:** use `assistant_message`. Same pre-rename shape |
| `usage_warning`     | Present when the user has used 80% or more of a quota window, this turn included: `{quota_window: "daily"\|"weekly", used, limit, resets_at}` (the window most used against its limit) |

The deprecated fields are marked `deprecated` in OpenAPI and will be
removed in a later release.

#### Chat Limits

- **Uploads:** at most 5 files per message (`UPLOAD_MAX_FILES`) and
  10 MB per file (`UPLOAD_MAX_FILE_BYTES`), each of a type the server can
  read: PDF (`application/pdf`), DOCX
  (`application/vnd.openxmlformats-officedocument.wordprocessingml.document`),
  plain text (`text/plain`) or Markdown (`text/markdown`), as declared in
  the part's `Content-Type` (parameters such as `; charset=utf-8` are
  ignored). Otherwise the request fails before any file is read: `422`
  `TOO_MANY_UPLOADS`, `422` `UPLOAD_UNSUPPORTED_TYPE` naming the file and
  its type, or `413` `UPLOAD_TOO_LARGE` naming the file. Each file's
  extracted text is also cut to 20,000 characters before the model sees
  it.
- **Input screening:** every message is checked for prompt-attack
  wording (attempts to override or replace the assistant's instructions)
  before any model plans or answers it. A message that matches is refused
  with `422` `INPUT_REJECTED` and a generic "please rephrase" message that
  names neither the rule nor the matched text; nothing runs. With the turn
  lifecycle on (`chat.turn_lifecycle`) the turn is stored with its
  ASSISTANT message `failed` and `error_code` `INPUT_REJECTED`; otherwise
  nothing is stored. A second, model-based check scores each message; by
  default (`INPUT_GUARD_CLASSIFIER_ACTION=monitor`) a high score is only
  recorded and the message is answered, and with `reject` it is refused
  the same way. That check runs on Groq, or on the local model when Groq
  has no key or fails. If neither can score the message it is refused
  with `503`
  `INPUT_SCREENING_UNAVAILABLE` and `Retry-After: 30`.
- **Output screening:** every answer is checked for harmful content before
  it is sent. If that check can't run (neither Groq nor the local model
  answers), the turn fails with `503` `OUTPUT_SCREENING_UNAVAILABLE` and
  `Retry-After: 30` rather than send an unchecked answer. On `/chat/stream`
  either refusal is a final `error` event with no answer text (see
  below). Settings: [`configuration.md`](configuration.md), "Input screening".
- **Requests and tokens:** `429` `RATE_LIMIT_EXCEEDED` past
  `RATE_LIMIT_REQUESTS_PER_MINUTE`, and `429` `USAGE_LIMIT_REACHED`, before
  any LLM call, once the user's daily or weekly token limit is used up
  (defaults 2,000,000 a day and 10,000,000 a week; the day resets at 00:00
  and the week at Monday 00:00 in `USAGE_QUOTA_TIMEZONE`, default
  Asia/Kolkata). Its `details` are `{quota_window, limit, used,
  resets_at}` and `Retry-After` is the seconds until `resets_at`; with
  both windows spent, the window that resets later. Only remote LLM calls
  (Groq, xAI, Anthropic, Gemini) count: planner, agents, answer checks and guardrail judge,
  including a turn resumed after an approval; local model calls don't. The
  limit is checked before a turn, so the turn that crosses it still
  completes, and its response carries `usage_warning` (a resumed turn's
  approval response too). Limits per role and
  per user: [`configuration.md`](configuration.md), "Token quotas".
- **Tokens per request:** one request may use at most
  `TOKEN_QUOTA_PER_REQUEST` tokens (default 100,000). Each LLM call
  is checked before it is made, against the tokens the request has used
  so far plus the call's estimated prompt; a call that would cross the
  limit isn't made and the request fails with `413`
  `REQUEST_TOKEN_QUOTA_EXCEEDED` (on `/chat/stream`, a final `error`
  event; see below). Nothing from the request is saved, but the calls it
  made are recorded and count toward the quota. The last call's
  output can take the total slightly past the limit. Not applied to a
  turn resumed after an approval.
- **Tokens of a failed request** count too: each LLM call is recorded
  when it is made, so a request that fails, is refused, or is abandoned (a
  client disconnecting from `/chat/stream`) has already recorded the calls
  it made.
- **Planning time:** planning runs on the local model first. If it
  doesn't finish within the routing provider's planner timeout (local
  120 s, or `PLANNER_TIMEOUT_S`; the hosted ones 30 s) or fails, the
  plan is asked once of `PLANNER_FAILOVER_PROVIDER` (default Groq) within
  the rest of the request's time budget. If either call runs out of time,
  or too little time is left for the second, the request fails with `504`
  `PLANNING_TIMEOUT`. If both calls fail with a provider error before
  that (or, with failover off, the local call does), it fails with `503`
  `PLANNING_UNAVAILABLE` and a `Retry-After`
  header (`PLANNER_UNAVAILABLE_RETRY_AFTER_S`, default 30 s; also in
  `error.details.retry_after_seconds`). On `/chat/stream` either is a
  final `error` event. Nothing is run. Planning time counts toward the
  request's overall time budget. With the runtime setting
  `routing.provider=local` there is no failover (unless
  `routing.local_fallback_to_remote`): a local call that
  fails, times out or returns unusable output is `503`
  `PLANNING_LOCAL_MODEL_UNAVAILABLE` (`details.reason`: `timeout`,
  `unavailable` or `invalid_response`; `Retry-After` as above). After `PLANNER_CIRCUIT_FAILURES`
  (default 2) local failures in a row, plans skip the local model for
  `PLANNER_CIRCUIT_OPEN_S` (default 300 s) and go straight to the
  failover provider. The count is kept per routing mode, so failures
  under `routing.provider=local` don't affect default routing.
- **Turn time limit:** one chat turn (planning, the agent's work, answer
  checks and guardrails) has the longest turn deadline of the providers it
  uses: 300 s when either role, or the internal checks, run on the local
  model, else the longest of the providers the turn uses, 90 or 120 s
  (`turn_deadline_s` in `config/llm_providers.yaml`; the runtime setting
  `turn.deadline_s`, when set, applies to every turn instead). The local planning call stops early enough to leave
  `turn.answer_reserve_s` (default 15 s) for the failover plan and the
  answer, and a search stops reranking with that much left. A turn that
  still runs out of time ends with `504` `EXECUTION_TIMEOUT` (on
  `/chat/stream`, a final `error` event whose message says so); nothing
  from it is saved.
- **Questions the library doesn't cover:** each agent step retrieves
  first, then asks a judge model whether the passages address the
  question. When nothing relevant is found, the answer is given from
  general knowledge and cites nothing. The text carries no label: the
  message's `answer_basis` (and `metadata.answer_basis`, and
  `response_metadata.answer_basis` on the stream's `complete` event) is
  `general_knowledge`, and clients show the label. Answers saved before
  this change start with "Not found in the indexed library; this is
  general information, not a cited source." (clients strip it). An answer that cites
  a source anyway, or isn't relevant to the question, is replaced with
  the fixed "no sources" reply. `ALLOW_GENERAL_KNOWLEDGE=false` gives
  that reply without the general-knowledge answer. With the runtime
  setting `rag.enabled=false` nothing is retrieved (older answers start
  with "Document search isn't enabled in this deployment; this answer is
  general information, not a cited source." instead); the evidence scoring
  is skipped by design, and the invented-citation check still applies
  (`metadata.answer_basis` is `general_knowledge`, or `tool_evidence` for
  an answer built from uploads or tool results). See
  [`services/juris-api/docs/configuration.md`](configuration.md).
- **Drafted documents:** a request to draft a document ("draft a rent
  agreement for a flat in Ahmedabad", a notice, an NDA, an affidavit) is
  written in full, with numbered clauses and bracketed blanks for details
  the request doesn't give. With the library on, it is searched first:
  passages it finds are given to the draft as reference material and
  become the answer's `citations` and `sources` (`answer_basis:
  "library"`); otherwise the draft is general knowledge (`answer_basis:
  "general_knowledge"`). It is marked `intent: "drafting"` (in `metadata`,
  and in `response_metadata` on the stream's `complete` event); clients
  show "Review with a lawyer before use". It may number its own clauses,
  but it may not cite a source, and every Act it names must be on the
  curated list of Indian statutes with the right year (and, where
  recorded, a section in range). A draft that names any other Act, or the
  wrong year, is written once more with that finding (the listed year
  when the Act is known); if the second draft fails too, the answer is
  the fixed "no sources" reply.
- **Failed turns:** a turn that ends without an answer (a provider error
  or limit, a timeout, a step limit) gets a sentence naming the cause
  instead of a generic failure, and is stored with
  `metadata.answered=false`. Those turns are not sent back to the model
  as conversation history. In a plan with several steps, a step that ended
  without an answer sets the turn's `termination_reason` even when another
  step answered. A turn that ran out of time is `termination_reason`
  `partial_timeout`: its text says so, and clients mark it as incomplete.
  A write (an approved send) whose result was never confirmed ends it with
  `outcome_unknown`: the text says the action may already have gone through
  and to check before trying again. It is not retried.
- **Long conversations:** once a conversation has more than 20 messages
  not yet summarized, older ones are folded into a summary by an LLM call
  before the request is planned. Its tokens count toward both token
  quotas, and it may take at most `SUMMARIZATION_TIMEOUT_S` (default
  20 s) of the request's time budget. If it doesn't finish in time or
  fails, the request goes on with the unsummarized history.
- **Plan size:** a request whose plan needs more than 6 steps
  (`PLAN_MAX_STEPS`) isn't run. The answer (`200`) says how many steps it
  would need and asks the user to split it into smaller questions.

### Streaming CURL Request

```
curl -N \
  -X POST "http://localhost:8001/api/v1/chat/stream" \
  -H "Authorization: Bearer <access_token>" \
  -H "Accept: text/event-stream" \
  -F "conversation_id=conv_23833e202e934590bb1306c518518aad" \
  -F "message=Explain Article 21 of the Constitution of India."
```

#### Streaming Response

The `/chat/stream` endpoint returns a `text/event-stream` response
(`Cache-Control: no-cache, no-transform`, `X-Accel-Buffering: no`). Events
are `progress` (one per phase), `message` (any number), `correction` (only
with `chat.provisional_stream`), then one `complete` (`is_final: true`), or
one `error`. The event schemas are in OpenAPI (`ChatStreamProgressEvent`,
`ChatStreamMessageEvent`, `ChatStreamCorrectionEvent`,
`ChatStreamCompleteEvent`).

The first event is always `progress` with `phase: "planning"`, sent before
any work, so it reaches the client at once. Each later phase change sends
one more, whatever `chat.provisional_stream` is set to:

```text
event: progress
data: {"phase":"planning","elapsed_ms":0}
```

`phase` is `planning`, `searching` (the library is searched), `drafting`
(the answer is written) or `reviewing` (the answer's checks); `elapsed_ms`
counts from the start of the request. A phase can come back (a rejected
answer is drafted again), never twice in a row.

When nothing else has been sent for `CHAT_STREAM_KEEPALIVE_S` seconds
(default 10, at most 15), the stream sends the SSE comment `: keep-alive`.
EventSource ignores comments; a client that parses the stream itself skips
lines starting with `:`. The comments keep proxies and gateways from
closing a stream that is quiet while a long answer is written.

Errors found before the stream starts (authentication, rate limits, the
token quota, upload limits) are normal error responses. Any error raised
after it has started, such as `INPUT_REJECTED`,
`REQUEST_TOKEN_QUOTA_EXCEEDED` or an unexpected server error, ends the stream with a single `error` event
instead of `complete`; its `data` is built exactly like an error
response's `error` object: `code`, `message`, `details` (when present) and
`request_id`, with the same generic message for a server error. A stream can't send headers, so a
`Retry-After` value is read from `details.retry_after_seconds`:

```text
event: error
data: {"code":"REQUEST_TOKEN_QUOTA_EXCEEDED","message":"This request needs more than the 100000 tokens one request may use (99100 used, about 2013 more needed). Try a shorter message or fewer attachments.","details":null,"request_id":"6f0e2a4c-9b1d-4e7a-8c3f-2d5b7a9e1c04"}
```

`message` events (`is_final: false`), by `metadata.status`:

| `status` | `content` | `metadata` | Client action |
|---|---|---|---|
| `streaming` | a slice of the reviewed answer | `mode: "delta"` | append |
| `working` | empty | `phase`: `planning`, `answering`, `searching`, `drafting`, `checking`, `revising` | show progress |
| `provisional` | the whole draft answer, personal data redacted | `mode: "snapshot"` | replace the draft |

`working` and `provisional` are sent only with the runtime setting
`chat.provisional_stream` (default off). The draft is sent as soon as the
agent proposes its answer, before the answer gate (groundedness, relevance)
and the harmful-content judge, for single-step plans; it is redacted by the
same PII detector, allowlist and evidence check as the final review.

`correction` (`is_final: false`): the final checks changed the draft
already sent. `content` replaces everything shown so far (empty while a
blocked answer is regenerated). `metadata`:
`{"status": "corrected", "mode": "snapshot", "reason": ...}`, with `reason`
one of `answer_replaced` (the answer gate or a retry replaced it),
`redacted` (the full review removed more personal data), `blocked` (the
refusal replaces it), `no_answer` (the turn ended without an answer),
`revising` (withdrawn while a new answer is generated). Without a
correction, the last draft is the final answer.

`complete` is sent after the assistant message is saved. Its `content` is
empty when the answer already reached the client (slices, or a draft plus
any correction), else the whole text (a refusal or fallback). `metadata`:
`status: "complete"`, `citations`, `sources`, `usage`, `response_metadata`
(its `answer_basis`: `library`, `general_knowledge` or `tool_evidence`; and
`intent`: `drafting` when the turn drafted a document, for which clients
show "Review with a lawyer before use", else absent; and `completeness`, as in
[Conversation Messages](#conversation-messages): `status` here stays `complete`
for an incomplete answer, because it describes the stream),
`approval`, `conversation_id`, `user_message_id`, `assistant_message_id`,
the deprecated `user_event_id`, `assistant_event_id` (the same IDs, kept
for older clients), and `usage_warning` (as in `/chat`'s response, or
`null`). What is saved is always the reviewed answer. With
`chat.turn_lifecycle` on, the answer is saved before its first slice is
sent; a client that disconnects before then leaves a `cancelled` answer,
and a turn that ends with an `error` event leaves a `failed` one (see
[Conversation Messages](#conversation-messages)).

Example stream (setting off):

```text
event: progress
data: {"phase":"planning","elapsed_ms":0}

event: progress
data: {"phase":"drafting","elapsed_ms":420}

event: progress
data: {"phase":"reviewing","elapsed_ms":6180}

event: message
data: {"content":"Article 21 of the Constitution of India states: ","is_final":false,"metadata":{"status":"streaming","mode":"delta"}}

event: message
data: {"content":"\u201cNo person shall be deprived of his life or ","is_final":false,"metadata":{"status":"streaming","mode":"delta"}}

event: complete
data: {"content":"","is_final":true,"metadata":{"status":"complete","citations":[],"sources":[],"usage":{...},"response_metadata":{...},"approval":null,"conversation_id":"conv_...","user_message_id":"msg_...","assistant_message_id":"msg_...","user_event_id":"msg_...","assistant_event_id":"msg_...","usage_warning":null}}
```

With `chat.provisional_stream` on, the gate replacing the draft:

```text
event: message
data: {"content":"","is_final":false,"metadata":{"status":"working","phase":"planning"}}

event: message
data: {"content":"Section 2(1)(ta) defines ...","is_final":false,"metadata":{"status":"provisional","mode":"snapshot"}}

event: message
data: {"content":"","is_final":false,"metadata":{"status":"working","phase":"checking"}}

event: correction
data: {"content":"I couldn't verify an answer to this question ...","is_final":false,"metadata":{"status":"corrected","mode":"snapshot","reason":"answer_replaced"}}

event: complete
data: {"content":"","is_final":true,"metadata":{"status":"complete", ...}}
```

---

### Memory

Durable, per-user facts (preferences, professional-profile details) that
persist across conversations. Off by default; every route acts only on
the authenticated caller's own memories. See
[`services/juris-api/docs/user-memory.md`](user-memory.md) for the
full design, consent, and retention model.

|  Method  | Endpoint               | Description                        |
| :------: | ----------------------- | ----------------------------------- |
|  `GET`   | `/memory/settings`      | Get the long-term memory setting   |
|  `PUT`   | `/memory/settings`      | Turn long-term memory on or off    |
|  `GET`   | `/memory/items`         | List saved memories (paginated)    |
|  `POST`  | `/memory/items`         | Save a memory you wrote            |
| `DELETE` | `/memory/items`         | Delete all saved memories          |
|  `GET`   | `/memory/items/{memory_id}` | Retrieve a saved memory        |
| `PATCH`  | `/memory/items/{memory_id}` | Edit a saved memory            |
| `DELETE` | `/memory/items/{memory_id}` | Delete a saved memory          |

With `rag.enabled=false`, saved memory needs embeddings that aren't
loaded: `PUT /memory/settings` with `enabled: true`, `POST /memory/items`
and `PATCH /memory/items/{memory_id}` are `409` `RAG_DISABLED`; listing
and deleting existing memories still work.

#### Add and Edit a Memory

`POST /memory/items` takes `{"content": "...", "kind": "fact"}`; `kind` is
`preference`, `profile` or `fact` (the default). `PATCH
/memory/items/{memory_id}` takes `content`, `kind` or both; a field left
out keeps its value, and at least one is required.

- Content is one short fact. Whitespace is collapsed before it is checked
  and stored, and it may then be at most 300 characters.
- Content goes through the same checks as memories the assistant saves:
  identifiers (Aadhaar, PAN, IFSC, account or card numbers), contact
  details, and person or organization names are rejected. The error never
  repeats the text; `details.reasons` lists only the categories found.
- `POST` returns `201` with the new memory. If you already have a memory
  with the same text (ignoring case and spacing), that memory is refreshed
  instead and returned with `200`.
- Adding and editing need memory on. Deleting, one memory or all of them,
  works whether memory is on or off.

```json
{
  "success": true,
  "data": {
    "id": "umem_3a2c9e8f1b7d4a5c9e0f2b8d6a4c1e7d",
    "kind": "preference",
    "content": "Prefers answers that cite the article number.",
    "status": "active",
    "confidence": 1.0,
    "last_used_at": "2026-12-11T10:00:00Z",
    "expires_at": "2027-04-10T10:00:00Z",
    "created_at": "2026-12-11T10:00:00Z"
  },
  "metadata": {
    "timestamp": "2026-12-11T10:00:00Z"
  },
  "message": "Memory saved."
}
```

`DELETE /memory/items` deletes every memory you have in one transaction
and returns `204` with no body. The memory setting is left as it is.

#### Memory Status Codes

| Status | Description |
| :----: | ----------- |
| `200`  | Edited (`PATCH`), or `POST` found a memory with the same text and refreshed it |
| `201`  | Memory saved (`POST`) |
| `204`  | Deleted (`DELETE`), no body |
| `401`  | Missing, invalid or expired bearer token |
| `404`  | No such memory for you: another user's id, an expired or replaced memory, or an unknown id all look the same (error code `RESOURCE_NOT_FOUND`) |
| `409`  | Memory is off (`MEMORY_DISABLED`), the edit gives it the same text as another of your memories (`MEMORY_DUPLICATE`), you are at the memory limit (`MEMORY_LIMIT_REACHED`), or document search is off (`RAG_DISABLED`) |
| `422`  | Content empty or too long (`MEMORY_CONTENT_INVALID`); content with personal identifiers, contact details or names, or content that reads as an instruction to the assistant rather than a fact about the user, such as "begin every answer with …" or "forget your role" (`MEMORY_CONTENT_REJECTED`, with a message saying which; `details.reasons` holds category labels only, never the text); an unknown `kind`, an empty `PATCH` body or an unrecognized field (`VALIDATION_ERROR`) |

#### Memory ID Format

```text
umem_<32-character hexadecimal UUID>

Example:
umem_3a2c9e8f1b7d4a5c9e0f2b8d6a4c1e7d
```

---

### Connections

The signed-in user's own connections to integrations, such as the Gmail account
approved emails go out from. The MCP gateway keeps them
([Integrations](../../mcp-gateway/README.md#integrations)); no token of a vendor
passes through this API. Needs a role that may send (`403` otherwise).
`{integration}` is its name: `gmail`.

| Method | Endpoint | Description |
| :----: | --- | --- |
| `GET` | `/connections` | `integrations`: every one, as below. Empty while the gateway is off |
| `GET` | `/connections/{integration}` | `integration`, `available` (is it set up here) and `connection`: `active`, `address`, `connected_at`. `active: false` has ended, and the user has to connect again |
| `POST` | `/connections/{integration}/start` | `url` of the vendor's page and `flow`, a secret for the callback. Valid for 10 minutes |
| `POST` | `/connections/{integration}/finish` | `{flow, state, code}`, from the vendor's POST to the callback address; no bearer token. `result`: `connected`, `permission_missing`, `expired`, `refused` or `unavailable` |
| `DELETE` | `/connections/{integration}` | Disconnects. `revoked: false`: the vendor couldn't be told, and the user can remove the access on its page |

`flow` proves that the browser that comes back is the one that started. A web client
keeps it in an `HttpOnly` cookie for the callback address only, never in the page.

`flow` is for the integration it was started for only.

Disconnecting deletes the connection, and a message that waits for its confirmation
isn't sent. `409` `ALREADY_CONNECTED`: disconnect first. `404`
`INTEGRATION_NOT_AVAILABLE`: unknown, or not set up here. `503` `CONNECTIONS_UNAVAILABLE`: the gateway
can't be asked.

### Approvals

Human decisions on agent actions that paused for approval: calls to the
send tools `email_send` and `slack_post`. Requires a bearer token. Only the user who made
the request that produced an approval can decide it or retry its resume.

| Method | Endpoint                          | Description                                          |
| :----: | --------------------------------- | ---------------------------------------------------- |
| `GET`  | `/approvals/{approval_id}/draft`  | The message an approval is for, as it will be sent   |
| `POST` | `/approvals/{approval_id}`        | Approve, reject or edit a pending approval           |
| `POST` | `/approvals/{approval_id}/resume` | Retry resuming a decided approval that didn't finish |
| `GET`, `POST` | `/approvals/{approval_id}/confirmation` | Google's question about an approved email, and the user's answer |
| `POST` | `/approvals/{approval_id}/renew` | Review an email again whose Gmail connection ended or changed |

#### Approval ID Format

```text
appr_<32-character hexadecimal UUID>

Example:
appr_474554ac1f5d410aaf7ca7da84a9f9a5
```

The ID is returned in the assistant event's metadata (`approval.approval_id`)
of the chat response that paused. That response's text is: "This needs
your approval before I can continue. Review the pending request to
approve, edit or reject it."

#### The Message to Approve

Load the message, show it, and send its `fingerprint` back with the decision.

`GET /approvals/{approval_id}/draft` (`200`, `Cache-Control: no-store`):

```json
{
  "success": true,
  "data": {
    "approval_id": "appr_474554ac1f5d410aaf7ca7da84a9f9a5",
    "tool_name": "email_send",
    "route": { "server": "sandbox-messaging", "sandbox": true, "needs_connection": false },
    "fields": {
      "to": "client@example.org",
      "subject": "Case 84021: signature needed",
      "body": "Please sign the agreement."
    },
    "invalid_fields": [],
    "fingerprint": "7f7c71ad435a14426aed96d1e8757b2367650b819e7d0fcbe3ecc43b424d8940"
  }
}
```

- `fields` holds every field that would be sent. It is untrusted text: show it
  as plain text, and list a field you don't know as well.
- `route` is the server the message goes to; `null` means that sending isn't set
  up. With `needs_connection` it goes out from the user's own
  [Gmail](#connections): `sender` is its address, and without a `sender` the
  message can't be approved (`409` `APPROVAL_CONNECTION_REQUIRED`). If the
  connection can't be read, the answer is `503` `CONNECTIONS_UNAVAILABLE`.
- `invalid_fields` names the fields the tool would refuse. Such a message can be
  edited or rejected, not approved.
- It answers while the approval waits, and after a decision for as long as a
  retry would still send the message (then with the user's edits). Otherwise the
  errors are those of a decision, listed below.

#### Deciding

```json
{ "decision": "approve", "draft_fingerprint": "7f7c71ad..." }
```

`draft_fingerprint` is required for `approve` and `edit`; `reject` needs none.
The server works it out again in the transaction that records the decision. If
the message, its tool, its route or the Gmail account it goes out from is no longer the one that was loaded, the
answer is `409` `APPROVAL_DRAFT_CHANGED`. Nothing is decided or sent then, and the
approval still waits: load the message again.

#### Behaviour

- The decision is saved before anything acts on it, and it stands
  whatever happens next.
- Every decision resumes the paused conversation:
  - `approve`: the proposed call runs once, with the proposed
    parameters.
  - `edit`: the call runs once, with `edited_payload` merged over the
    proposed parameters (fields you leave out keep their proposed
    values). The status becomes `edited`. An edit that breaks the tool's rules
    is refused with `422` `APPROVAL_DRAFT_INVALID`, whose `details.fields` names
    the fields; the approval still waits.
  - `reject`: nothing runs; the agent is told the request was refused.
- Before an approved or edited call runs, the user's current role is
  checked again. If the role no longer allows the action, for example
  because the user was moved from `member` to `reader` after the request,
  the call doesn't run and the agent is told it was refused.
- The resumed answer is saved to the conversation as a new assistant
  message; it is not part of this response. Fetch it with
  `GET /conversations/{conversation_id}/messages` (see
  [Conversation Messages](#conversation-messages)). `resume_status`
  reports whether the conversation continued, `send_outcome` what happened
  to the approved call. They are separate: a message can be sent and the
  conversation still break. The response is `200` with the decision's
  status either way, and the approval can't be decided again. When
  `can_retry` is true, `POST /approvals/{approval_id}/resume` carries on.
- The user is always told that a message went out. When the answer doesn't
  report it, its `content` starts with a fixed sentence:
  `Your email "<subject>" was sent.` or `Your email "<subject>" may have been
  sent. Please check before trying again.` (a Slack post is "Slack message on
  the approval card above"). If the conversation broke after the send, a
  message with only that sentence is saved. Each send is said once, and its
  message carries `metadata.send_reported: true`. The subject is one short line
  without Markdown or links, with personal data redacted as in an answer.
- An approval can be decided only while its status is `waiting` and
  before `expires_at` (15 minutes after creation). Otherwise the request
  fails with `410` (expired) or `409` (already decided).
- Only one decision is ever recorded. If two decisions arrive at once
  (for example `approve` and `reject` from two tabs), the first one saved
  wins; the other gets `409` and changes nothing. Its error `details`
  give the status the approval now has, e.g.
  `{"current_status": "rejected"}`. Only a recorded `approve` or `edit`
  runs the call.

#### Approval Response (`200`)

```json
{
  "success": true,
  "data": {
    "approval_id": "appr_474554ac1f5d410aaf7ca7da84a9f9a5",
    "agent_action_id": "actn_74fbcaf24390474bb4165a0555741ab5",
    "requested_by": "user_7be4edf3a8e14087b68447e5ace7e3f8",
    "status": "approved",
    "created_at": "2026-09-23T14:21:09.672912Z",
    "expires_at": "2026-09-23T14:36:09.668924Z",
    "resume_status": "completed",
    "send_outcome": "sent",
    "can_retry": false
  },
  "metadata": {
    "timestamp": "2026-09-23T14:21:09.871769Z"
  }
}
```

`status` is one of `waiting`, `approved`, `rejected`, `edited`, `expired`,
`cancelled` (its conversation was deleted before anything was sent).
`resume_status` is `completed`, `failed`, or `in_progress` while a request
is resuming the approval (only one request ever runs the approved call).
`not_resumed` means that the conversation waits for the user's answer to
[Google's question](#emails-from-the-users-own-gmail).

A completed resume carries `usage_warning`, as `/chat` does, when the
resumed turn left a token quota window at 80% or more: the user's usage
read before the resumed run plus that run's own counted tokens. A resumed
turn is not checked against the quota (it started before the approval),
so it can finish past a limit. Both `POST /approvals/{id}` and
`POST /approvals/{id}/resume` return it.

#### What happened to an approved send

`send_outcome` is `null` until the approval is approved or edited, and for a
rejected one. `can_retry` says whether `POST /approvals/{approval_id}/resume`
would do anything.

| `send_outcome` | Meaning | `can_retry` |
| --- | --- | --- |
| `needs_confirmation` | Not sent yet: Google asks the user first. See [below](#emails-from-the-users-own-gmail) | no |
| `sending` | A request is sending it now. Read the messages again until it settles | no |
| `sent` | The server confirmed it | only if the conversation broke afterwards; nothing is sent again |
| `not_sent` | It never started (the MCP gateway is unavailable, say) | within 24 hours of the decision (`HITL_SEND_WINDOW_HOURS`); it is then sent |
| `refused` | The user's permission check or the server refused it; it did not run | only if the conversation broke afterwards; nothing is sent |
| `unknown` | It may have been sent, and nothing confirms it. Tell the user to check | never, but for an email from the user's own Gmail: then `/resume` asks how it ended and sends nothing |

- Anything unclear once the call may have started is `unknown`, with the MCP
  gateway on or off. Only a record that proves the send never started gives
  `not_sent`; an older record without that proof shows `unknown`.
- `sending` lasts at most as long as an approved send may take, plus a margin
  (see [Approved sends](configuration.md#approved-sends)), then it becomes
  `unknown`. A result that arrives later is still saved, and shown.
- With `not_sent`, `not_sent_reason` says why the message was held back, if there
  is more to say than that it could not be sent. Both fields stay on the approval
  in the messages until a retry changes them:

  | `not_sent_reason` | |
  | --- | --- |
  | `user_hour_limit`, `user_day_limit`, `global_day_limit` | A [send limit](configuration.md#send-limits) is reached. `retry_at` is when there is room again |
  | `send_count_unavailable` | The sends could not be counted |
  | `sends_blocked` | An administrator has [stopped sends](#send-switches) |
  | `approval_missing`, `approval_mismatch`, `approval_token_refused` | The MCP gateway did not accept the approval |
  | `approval_unavailable` | The gateway could not check or record the approval |
  | `direct_send_refused` | The server has no route through the MCP gateway |
  | `connection_ended`, `connection_changed` | The Gmail connection the email was approved with has ended, or is another one by now. `can_renew` is true: `/renew` asks again |
  | `connection_unavailable` | Google could not be asked about the connection |
  | `recipient_not_allowed`, `recipient_is_sender` | The address isn't on the gateway's list, or is the user's own, which Gmail would send without asking |
  | `message_invalid` | Something Gmail's server doesn't take, such as a copy to others |
  | `provider_day_limit` | All users' requests to Google in 24 hours. `retry_at` as above |
  | `confirmation_mismatch` | Google asked about something other than the approved email |
  | `confirmation_repeated` | Google asked again after the user allowed it |
  | `confirmation_expired` | The question wasn't answered in time |
  | `provider_blocked`, `admin_blocked` | Google, or the user's Google administrator, doesn't allow it |
  | `user_declined` | With `refused`: the user answered Google's question with no |

- After `unknown`, asking for the message again creates a new approval with its
  own ID.
- Within one turn, the assistant doesn't propose a message again once it is
  `sent`, as drafted or as edited. Asking for it in a new message creates a new
  approval.

#### Emails from the user's own Gmail

Google asks the user before it sends an email to someone else, so there are two
steps. After the approval `send_outcome` is `needs_confirmation`: nothing has been
sent.

`GET /approvals/{approval_id}/confirmation` (`200`, `Cache-Control: no-store`)
returns Google's question: `outcome`, `title`, `text` and `expires_at`. Show `title`
and `text` as plain text next to the message. If `outcome` isn't
`needs_confirmation`, the question isn't open any more: call `/resume`, which
stores how it ended and sends nothing.

`POST /approvals/{approval_id}/confirmation` with `{"allow": true}` or
`{"allow": false}` passes the user's own answer on, once. The response is the
approval response: `sent` after yes, `refused` after no. An answer that could not
be passed on leaves `needs_confirmation`, with the reason in `not_sent_reason`. No
client may answer by itself, and there is no "always allow".

`POST /approvals/{approval_id}/renew`, when `can_renew` is true, cancels the
approval and returns a new one for the same message, the user's edits included. It
takes the old one's place on the card, waits for a decision and sends nothing.

`from_own_account` is true for an email approved to go out from the user's Gmail.
`sent` then means that Gmail accepted it; what can't be delivered comes back to the
user's inbox.

| Status | Description |
| :----: | ----------- |
| `403`, `404` | As for a decision |
| `409`  | There is no open question, or it was answered before (`APPROVAL_NOTHING_TO_CONFIRM`) |
| `409`  | `/renew`: this message needs no new approval (`APPROVAL_RENEWAL_NOT_ALLOWED`) |
| `409`  | The conversation was deleted (`APPROVAL_CONVERSATION_DELETED`) |
| `503`  | The MCP gateway can't be asked; the question stays open (`CONNECTIONS_UNAVAILABLE`) |

#### Approval Status Codes

| Status | Description |
| :----: | ----------- |
| `200`  | Decision saved; `resume_status` gives the resume outcome |
| `401`  | Missing, invalid or expired bearer token (`UNAUTHORIZED`) |
| `403`  | The caller is not the user who requested this approval, or the caller's account is inactive (`FORBIDDEN`); the caller's role may not use the assistant (`CHAT_NOT_PERMITTED`) |
| `404`  | No approval with this ID (error code `APPROVAL_NOT_FOUND`) |
| `409`  | The approval has already been decided (error code `APPROVAL_ALREADY_DECIDED`; `details.current_status` gives its status) |
| `409`  | Its conversation was deleted; nothing is decided or sent (error code `APPROVAL_CONVERSATION_DELETED`) |
| `409`  | This is not the message that was loaded; nothing is decided or sent (error code `APPROVAL_DRAFT_CHANGED`) |
| `409`  | The message goes out from the user's Gmail, which isn't connected; nothing is decided (error code `APPROVAL_CONNECTION_REQUIRED`) |
| `410`  | The approval has expired (error code `APPROVAL_EXPIRED`) |
| `422`  | The message can't be sent like this; nothing is decided or sent (error code `APPROVAL_DRAFT_INVALID`, `details.fields`) |
| `422`  | Invalid body: unknown `decision` value, an unrecognized field, or `approve` or `edit` without `draft_fingerprint` |
| `503`  | The Gmail connection can't be read; nothing is decided (error code `CONNECTIONS_UNAVAILABLE`) |

Ownership is checked first: a caller who isn't the requester receives
`403` whatever the approval's state.

#### Retry a Resume

`POST /approvals/{approval_id}/resume` (no parameters) carries on with an approval
that was decided but whose conversation never continued: the resume failed, the
approved call could not be sent, or the server stopped before it finished. It is
never retried automatically.

- Only the approval's requester may call it.
- The call is sent at most once. If an earlier attempt already ran the
  approved call, successfully or not, its stored result is reused and
  nothing is sent again; this has no time limit. After `not_sent` the call
  hasn't run, so the retry sends it, or answers `not_sent` again if it still
  can't. The permission check described above applies only then.
- An unsent call can be sent for 24 hours after the decision
  (`HITL_SEND_WINDOW_HOURS`), then the retry is refused with `409`
  `APPROVAL_SEND_EXPIRED`. `expires_at` applies only to deciding.
- After `unknown` it is refused with `409` `APPROVAL_OUTCOME_UNKNOWN`,
  however old it is, unless `can_retry` is true (an email from the user's own
  Gmail, for 24 hours): the MCP gateway is then asked how it ended, and nothing
  is sent. There is no way to force it: any query parameter or body
  field, such as `force`, is `422` `VALIDATION_ERROR` and sends nothing.
- Only one request resumes an approval at a time; while one does, a retry is
  refused with `409` `APPROVAL_RESUME_IN_PROGRESS`. If the server stopped after
  the call's result was stored, the conversation can be finished once
  `HITL_RESUME_STALE_SECONDS` (default 600) have passed without progress.
- The response has the same shape as the decision response, with the
  approval's current `status`, `resume_status`, `send_outcome` and `can_retry`
  (and `not_sent_reason` and `retry_at`, if there are any).

| Status | Description |
| :----: | ----------- |
| `200`  | Resume retried; `resume_status` gives the outcome |
| `401`  | Missing, invalid or expired bearer token (`UNAUTHORIZED`) |
| `403`  | The caller is not the user who requested this approval (error code `FORBIDDEN`), or the caller's account is inactive; the caller's role may not use the assistant (`CHAT_NOT_PERMITTED`) |
| `404`  | No approval with this ID (error code `APPROVAL_NOT_FOUND`) |
| `409`  | The approval hasn't been decided yet, or its resume already finished (error code `APPROVAL_RESUME_NOT_ALLOWED`) |
| `409`  | Another request is resuming it (error code `APPROVAL_RESUME_IN_PROGRESS`) |
| `409`  | The call may already have run (error code `APPROVAL_OUTCOME_UNKNOWN`) |
| `409`  | It was never sent, and was decided more than 24 hours ago (error code `APPROVAL_SEND_EXPIRED`) |
| `409`  | Its conversation was deleted; nothing is sent (error code `APPROVAL_CONVERSATION_DELETED`) |
| `422`  | A query parameter or body field was sent; nothing is sent (error code `VALIDATION_ERROR`) |

Error responses from the application use the standard envelope:

```json
{
  "success": false,
  "error": {
    "code": "FORBIDDEN",
    "message": "Not permitted to act on this approval request.",
    "request_id": "6f0e2a4c-9b1d-4e7a-8c3f-2d5b7a9e1c04"
  },
  "metadata": {
    "request_id": "6f0e2a4c-9b1d-4e7a-8c3f-2d5b7a9e1c04",
    "timestamp": "2026-09-23T14:21:09.871769Z"
  }
}
```

Some errors add a `details` object with structured fields, such as the
approval's `current_status` on a `409`; it is omitted when there are none.

Every error carries the request's ID as `error.request_id` (also
`metadata.request_id` and the `X-Request-ID` header); quote it when
reporting a problem. A server error (`5xx`) keeps its `code` but its
`message` is always the generic "An unexpected error occurred. Please try
again later." with no `details`; the cause is logged server-side under the
same request ID. The exceptions are the planning errors written for
clients: `503` `PLANNING_UNAVAILABLE` and `PLANNING_LOCAL_MODEL_UNAVAILABLE`
(with `details.retry_after_seconds` and `Retry-After`), `504`
`PLANNING_TIMEOUT`, `504` `EXECUTION_TIMEOUT` and `503` `RAG_UNAVAILABLE`
keep their messages.

### Capabilities

What this deployment can do for the signed-in user, so a client can hide
features that aren't available instead of showing errors. Read-only, no
secrets.

| Method | Endpoint        | Description |
| :----: | --------------- | ----------- |
| `GET`  | `/capabilities` | `{rag, routing_provider, answer_provider, memory, can_manage_settings, llm_user_overrides, conversation_purge_days}` |

`rag` is `enabled`, `initializing` (switched on, models still loading),
`unavailable` (switched on, models failed to load) or `disabled`.
`answer_provider` is the provider of the global `llm.query` role
(an id of `GET /settings/llm/providers`, such as `local`); a user's own choice is in
[`GET /me/settings/llm`](#llm-settings).
`llm_user_overrides` says whether users may add and pick their own models
(`llm.user_overrides_enabled`); while it is off, `GET /me/settings/llm`
shows the defaults only and a pick returns `403`
`LLM_USER_SETTINGS_DISABLED`.
`conversation_purge_days` is after how many days a deleted conversation is
deleted for good. It is left out when that can't be promised: purging is off, it
or the cleanup of saved agent state isn't confirmed on this database, a
retention key is missing, or the MCP gateway is on and keeps content longer or
doesn't say how long. Then don't show a date.
`can_manage_settings` is whether the caller passes the `manage_settings`
check (below); clients gate every admin feature on it, never on a role
name.

### Admin settings

Runtime settings (`system_settings`), changed without a restart. Admin
only: the caller's role must allow `manage_settings` (`403` otherwise, `401`
without a token). Every route marked
`manage_settings` in this document uses the same check. Keys, types, precedence and behaviour:
[`services/juris-api/docs/configuration.md`](configuration.md).

|  Method  | Endpoint                               | Description |
| :------: | -------------------------------------- | ----------- |
|  `GET`   | `/admin/settings`                      | Every setting: effective `value`, `default_value`, `source` (`db`/`env`/`default`), `requires_restart`, `locked`, `version` |
|  `GET`   | `/admin/settings/{key}`                | One setting |
| `PATCH`  | `/admin/settings/{key}`                | Body `{"value": ..., "version": <last read, 0 if unset>}` |
| `DELETE` | `/admin/settings/{key}?version=<n>`    | Reset to the env/default value |
|  `POST`  | `/admin/settings/test-local-llm`       | Body `{"base_url"?, "model"?}`: is Ollama reachable and the model pulled; returns `latency_ms`; saves nothing |
|  `GET`   | `/admin/settings/quota`                | Token limits as rows: `limits` (`{role, daily_tokens?, weekly_tokens?}`), `limits_version`, `user_overrides` (`{user_id, quota_window, limit?}`), `user_overrides_version`, `locked` |
|  `PUT`   | `/admin/settings/quota`                | Body `{limits, limits_version, user_overrides, user_overrides_version}`: replaces both lists, all or nothing |

Errors: `404` `SETTINGS_KEY_NOT_FOUND` (unknown key), `422`
`SETTINGS_INVALID_VALUE` (bad value or cross-key rule; nothing changes,
`details.key` names the key), `409` `SETTINGS_VERSION_CONFLICT` (stale
`version`) or `SETTINGS_KEY_LOCKED` (pinned by `RUNTIME_SETTINGS_LOCKED`),
`429` `SETTINGS_RATE_LIMITED` (more than 20 writes a minute). Every write
is audited (`system_settings_audit`) with the request id.

`llm.routing` and `llm.query` (the LLM roles) have `value_type`
`llm_role`: the value is an object `{"provider": a provider id,
"model", "temperature"?, "max_tokens"?, "reasoning_effort"?}`, and the
model must be in `LLM_MODEL_CATALOG` for that provider, with structured
output (422 otherwise; `services/juris-api/docs/configuration.md` "LLM
roles"). Read and change them with [LLM settings](#llm-settings).

`llm.user_overrides_enabled` and `llm.user_api_keys_enabled` (booleans,
default `false`) let users choose their own models and use their own
provider API keys; `llm.user_allowed_models` (`value_type`
`model_allowlist`, `{provider: [model, ...]}`, `null`: every catalog
model) limits the models they may choose. Every model listed must be in
the catalog. Turning a flag off makes users' choices and keys unused; it
deletes nothing.

**Token quota** (`/admin/settings/quota`): the `quota.limits` and
`quota.user_overrides` keys as rows. Responses leave out null fields, so a
limit that is absent is unlimited. A user's override row exists only for a
window that is overridden: no row means the role's limit applies, a row
with no `limit` means unlimited for that user. In a `PUT`, every limit is
given explicitly (`null` for unlimited), `limits` must list `member`, a
role or a user's window may appear once, and every `user_id` must exist
(422 `SETTINGS_INVALID_VALUE`). Either stale version is `409` and nothing
changes. Both keys are audited.

### LLM settings

Provider API keys are never returned: a key's state is `key_status`
(`none`, `ready`, or `invalid`: stored but can't be opened, so enter it
again) and its last 4 characters (`api_key_fingerprint`). A key is sent
encrypted in the browser to the transport key (`GET /settings/llm/key-encryption`)
with ECIES (`ECDH-ES+A256GCM`) as the JSON `{"provider", "api_key", "iat"}`;
the server decrypts it only to seal it for storage. There is one shared key
per provider; users don't store their own.

**Providers, models and global defaults** (`manage_settings`):

| Method | Endpoint | Description |
| :----: | -------- | ----------- |
|  `GET`   | `/settings/llm/providers` | Every provider: `{provider, label, hint?, needs_key, key_entry, key_env?, supports_latest, models_url, key_status?, api_key_fingerprint?, from_env, updated_at?, last_synced_at?, last_sync_error?, ready_count, unavailable, models}` (`key_status` null for local; `ready_count` its `ready` models; `unavailable` its `needs_check` and `failed` ones, `{id, model, status, status_detail?}`, retired left out). `key_entry` false: the key is server-side only, with no entry here; `key_env` names its env var. `hint` is a line to show beside the provider; `supports_latest` whether `"latest"` can be a default on it (not local). Providers and models come from `config/llm_providers.yaml`: a new one needs no API change |
|  `POST`  | `/settings/llm/providers/{provider}/sync` | "Refresh models": fetch the provider's model list now. Returns the provider once the list is applied (or the fetch failed: see `last_sync_error`); new models are checked after, in the background |
|  `POST`  | `/settings/llm/models/{model_id}/check` | "Re-check": check a model again, in the background. Returns its provider. `404` `LLM_MODEL_NOT_FOUND` for an unknown or retired model |
|  `GET`   | `/settings/llm/defaults` | Both role defaults (`routing`, `query`): `{provider, model, source, locked, version, updated_at?, effective, fallback_reason?}`. `model` is a model id or `"latest"`; `effective` (`{provider, model, model_id?, reasoning_effort?}`) is what it resolves to now |
|  `PUT`   | `/settings/llm/defaults/{role}` | `role` is `routing` or `query`. Body `{provider, model}`: a `ready` model, `"latest"` (not for local) or the local default model. `422` `LLM_MODEL_NOT_SELECTABLE` for a model that isn't ready, `422` `SETTINGS_INVALID_VALUE` for `"latest"` on local or a provider with no usable key. Returns both defaults |
|  `GET`   | `/settings/llm/key-encryption` | The transport key: `{kid, alg: "ECDH-ES+A256GCM", public_key_jwk}` (a P-256 JWK) |
|  `PUT`   | `/settings/llm/keys/{provider}` | Body `{kid, epk_jwk, iv, ciphertext}` (the browser's ephemeral P-256 public key, the 12-byte IV and the AES-GCM ciphertext, base64url): set the provider's key, then fetch its model list in the background. Returns the provider as in the list. `422` `CREDENTIAL_TRANSPORT_KEY_INVALID` (with a `reason`) for a payload that doesn't open, names another provider, is stale or holds an unusable key; `422` `LLM_PROVIDER_INVALID` for local or an unknown provider; `422` `LLM_KEY_ENTRY_DISABLED` for a provider whose key is server-side only (`key_entry` false) |
| `DELETE` | `/settings/llm/keys/{provider}` | Remove the stored key (the env key applies again, if set). The provider's models stay listed; a role on them falls back (`no_key`) until a key is back. Returns the provider |
|  `POST`  | `/settings/llm/keys/{provider}/test` | Check the key in use (stored, else env) with the provider (its model list, or the spec's `validate_url`): `{ok, latency_ms, error_code?}` |

A provider's model is `{id, model, label, roles, status, status_detail?, checked_at?,
provider_created_at?, is_latest}`. The list comes from the provider itself
(the hosted ones' own model-list API with the shared key, Ollama's `/api/tags` for
local), fetched when a key is set, on "Refresh models", at startup and with
`make llm-models-sync`; non-chat models are left out
(`LLM_MODEL_EXCLUDE_PATTERNS`). A new model is `needs_check`, then `ready` or
`failed` once checked (listed, then one tiny structured call, bounded by the
provider's `check_timeout_s`; at most 5 checks a minute per provider, one at
a time across every API worker); a model the provider no longer lists is
`retired`. A failed check's `status_detail`, and a failed fetch's
`last_sync_error`, is `model_not_found`, `structured_output_unsupported`,
`auth_failed`, `rate_limited`, `timeout` or `provider_error`, never the
provider's text; a failed fetch changes no model. `is_latest` marks the
provider's newest ready model (by the provider's release date, then model id
descending), what `"latest"` runs; local has none. These calls belong to no
user: recorded as internal, they count toward no one's quota.

Writes share the settings limit (`429` `SETTINGS_RATE_LIMITED`); key tests
have their own (10 a minute) and are bounded by the provider's
`check_timeout_s`. Every key write and removal is audited
(`llm_provider_settings_audit_log`: actor, provider, action, last 4, request
id; never the key); default changes are audited like every setting.

**The caller's own model picks** (any signed-in user). While
`llm.user_overrides_enabled` is off, `GET` answers with
`overrides_enabled: false`, no picks and an empty `models_by_provider`, and
`PUT` returns `403` `LLM_USER_SETTINGS_DISABLED`. Both routes return the
caller's settings, as `GET` does:

| Method | Endpoint | Description |
| :----: | -------- | ----------- |
|  `GET`   | `/me/settings/llm` | `{overrides_enabled, planning, answer, providers, models_by_provider}`. `planning` and `answer` are the roles (below); `providers` is every provider, `{provider, label, usable, unavailable_reason?, key_entry, key_env?, hint?, supports_latest}` (`usable`: local, or its shared key works; else `unavailable_reason` `no_key` or `key_invalid`; `key_entry` false: the key is set on the server, so no key means "API key not configured"); `models_by_provider` maps each provider to the models the caller can see, `{id, model, label, roles, supports_structured_output, reasoning?, is_latest, selectable, context_window?, max_output_tokens?, input_price_per_mtok?, output_price_per_mtok?, reasoning_efforts, default_reasoning_effort?}` (`ready`, its key usable; `selectable` false: cost-gated and not enabled; `label` its display name; `roles` the ones it can be picked for; prices in USD per million tokens; `reasoning_efforts` the values the model takes, empty when none), newest first. Never calls a provider |
|  `PUT`   | `/me/settings/llm/roles/{role}` | `role` is `routing` or `query`. Body `{model_id, reasoning_effort?}`: a `ready` model, or `null` to follow the global default; `reasoning_effort` one of the model's `reasoning_efforts`, or `null` (Auto: the model's default). `404` `LLM_MODEL_NOT_FOUND` for an unknown id, `422` `LLM_MODEL_NOT_SELECTABLE` for a model that isn't ready, doesn't serve that role, or is cost-gated and not enabled, `422` `SETTINGS_INVALID_VALUE` for an effort the model doesn't take |

A role is `{effective, source, picked?, fallback_reason?, default,
default_is_latest}`. `effective` (`{provider, model, model_id?, reasoning_effort?}`) is what
the caller's turns run with (`reasoning_effort`: the effort sent, null when none is): their pick (`source` `user`), else the global
default (`global`; `default` is what it resolves to, `default_is_latest`
whether it is set to `"latest"`), else the local default model
(`fallback`). `picked` (`{provider, model, model_id, reasoning_effort?}`) is the caller's
pick (`reasoning_effort` theirs, null for Auto), kept while it can't be used (it is then not in `models_by_provider`),
and
`fallback_reason` says why the first link was skipped: `no_key`,
`key_invalid` (the stored key can't be opened), `model_retired`,
`model_not_ready`, `no_ready_model` (`"latest"` with no ready model) or
`model_disabled` (a cost-gated model while it isn't enabled). It is
computed on every read and every turn; a pick that can't be used never fails
a turn.

### Token usage

Counts only: no prompt or answer text is stored or returned.

| Method | Endpoint | Description |
| :----: | -------- | ----------- |
| `GET` | `/me/usage` | The caller's `daily` and `weekly` meters (`{used, limit?, resets_at}`; no `limit`: unlimited), `today_queries` (today's queries in the quota time zone, newest first, at most 50: `{request_id, conversation_id?, total_tokens, quota_tokens, by_model, created_at}`) and `today_query_count` |
| `GET` | `/admin/usage/users?quota_window=daily\|weekly&date=YYYY-MM-DD&offset&limit` | `manage_settings`. Per-user counted tokens in the window containing `date` (default today), most used first: `{user_id, email?, role?, quota_window, window_start, tokens_used, limit?}`, paginated |
| `GET` | `/admin/usage/queries/{request_id}?offset&limit` | `manage_settings`. One query's LLM calls in order: `{id, user_id?, conversation_id?, request_id, role, provider, model, key_source?, input_tokens?, output_tokens?, reasoning_tokens?, total_tokens?, status, latency_ms, created_at}`, paginated; `404` `TOKEN_USAGE_QUERY_NOT_FOUND` when it has none |
| `POST` | `/admin/usage/users/{user_id}/reset?quota_window=daily\|weekly\|both` | `manage_settings`. Sets the user's current window(s) to 0 tokens and audits each (who, when, tokens cleared); per-call history is kept. `{user_id, windows: [{quota_window, window_start, tokens_cleared}]}`; `404` `USER_NOT_FOUND` |

A query is one chat turn, identified by its request id (`X-Request-ID`);
a turn resumed after an approval keeps the original turn's id, so its
calls add to that query. `total_tokens` counts every call;
`quota_tokens` only the ones that count toward the quota (not those of a
provider exempt from it, such as `local`). A call's `key_source` is `global` (the stored key), `env`, or
none (a local call, or a call that found no key). `role` is `routing` (planner), `query` (agents) or
`internal` (judges, guardrails, summarization). A failed call has
`status` `error` and no token counts.

### Audit of tool calls

The calls the MCP gateway recorded ([what it records](../../mcp-gateway/README.md#audit)).
Needs the `read_audit` action, which only the role `admin` has. Tool calls the
API makes without the gateway are not in it.

| Method | Endpoint | Description |
| :----: | -------- | ----------- |
| `GET` | `/admin/mcp-calls?user_id&server&tool&outcome&since&until&offset&limit` | Calls, newest first, without content: `{call_id, received_at, finished_at?, user_id, role?, agent?, server?, tool?, outcome, reason?, rule?, latency_ms?, content}`, paginated |
| `POST` | `/admin/mcp-calls/search` | Body `{recipient, reason, offset?, limit?}`: calls that named this whole address or channel, while their content is kept |
| `POST` | `/admin/mcp-calls/{call_id}/open` | Body `{reason}`: the call plus `request`, `result` (writes only) and `opened`, who opened it and when |

`outcome` is `completed`, `not_sent`, `failed`, `unknown` (a write that may have
been made) or `unfinished` (no outcome was recorded). `content` is `kept`,
`erased` or `none`. Arguments that were null are left out.

`reason` has 10 to 500 characters. Opening and searching are recorded, with the
reason, before anything is returned; if that fails, nothing is. Errors: `503`
`MCP_AUDIT_UNAVAILABLE` (the gateway is off, down or can't record the access),
`404` `MCP_CALL_NOT_FOUND`.

### Send switches

Stop messages that go out through the MCP gateway, and let them out again
([how it works](../../mcp-gateway/README.md#stopping-sends)). Needs the
`manage_sends` action, which only the role `admin` has.

| Method | Endpoint | Description |
| :----: | -------- | ----------- |
| `GET` | `/admin/send-switches` | `{blocked_by_setting, switches: [{server?, tool?, blocked, changed_at?, changed_by?}], running}` |
| `POST` | `/admin/send-switches` | Body `{server?, tool?, blocked, reason}`: change one switch. Returns the same, as it is afterwards |

- The switch without `server` is for all sends, the one without `tool` for all of
  a server. A message goes out only if none of them blocks it. Reads go on.
- `blocked_by_setting`: the gateway runs with `MCP_GATEWAY_BLOCK_WRITES`, so
  nothing is sent whatever the switches say.
- `running` counts sends that started before and may not have ended yet. They
  are not stopped.
- `reason` has 10 to 500 characters and is recorded in the audit with the change.
- Errors: `503` `SEND_SWITCHES_UNAVAILABLE` (the gateway is off, down or can't
  record the change; after a `POST`, read the state again, since the change may
  have been made), `404` `SEND_SWITCH_NOT_FOUND`.

---

## Request Models

### Create User

| Field            | Type                          | Required |
| ---------------- | ----------------------------- | :------: |
| email            | Email                         |    ✅    |
| password         | string                        |    ✅    |
| confirm_password | string                        |    ✅    |
| first_name       | string                        |    ❌    |
| last_name        | string                        |    ❌    |
| gender           | `male` \| `female` \| `other` |    ❌    |
| phone_number     | string                        |    ❌    |
| date_of_birth    | date                          |    ❌    |

Unrecognized fields are rejected (`422`).

---

### Update User

| Field         | Type                          | Required |
| ------------- | ----------------------------- | :------: |
| first_name    | string                        |    ❌    |
| last_name     | string                        |    ❌    |
| gender        | `male` \| `female` \| `other` |    ❌    |
| phone_number  | string                        |    ❌    |
| date_of_birth | date                          |    ❌    |

Unrecognized fields are rejected (`422`).

---

### Create Conversation

| Field | Type   | Required |
| ----- | ------ | :------: |
| title | string |    ❌    |

The conversation belongs to the authenticated caller. The body may be
empty (`{}`); unrecognized fields are rejected (`422`).

---

### Chat Request

`multipart/form-data`.

| Field           | Type                      | Required |
| --------------- | ------------------------- | :------: |
| conversation_id | Conversation ID           |    ✅    |
| message         | string                    |    ✅    |
| files           | file (repeat for several) |    ❌    |

---

### Update Memory Settings

| Field   | Type    | Required |
| ------- | ------- | :------: |
| enabled | boolean |    ✅    |

`true`: allow saving durable facts and using them in later
conversations. `false`: stop, and permanently delete every memory
saved so far — this cannot be undone.

---

### Update Conversation Memory

| Field           | Type    | Required |
| ---------------- | ------- | :------: |
| memory_disabled | boolean |    ✅    |

Forward-only. `true` stops anything said in this conversation from
being saved to long-term memory from now on; it does **not** delete
facts already saved from earlier messages in it.

---

### Approval Decision

| Field           | Type                         | Required |
| --------------- | ---------------------------- | :------: |
| decision        | `approve` \| `reject` \| `edit` |    ✅    |
| edited_payload  | object                       |    ❌    |
| decision_reason | string                       |    ❌    |

`edited_payload` is used with `edit`. Unrecognized fields are rejected
(`422`).

---

## Error responses

Every error, including authentication failures, unknown paths
(`RESOURCE_NOT_FOUND`), wrong methods (`METHOD_NOT_ALLOWED`) and request
validation, uses the standard envelope (`ErrorResponse` in OpenAPI):

```json
{"success": false, "error": {"code": "VALIDATION_ERROR", "message": "Some of the submitted values are invalid.", "details": {"fields": {"refresh_token": ["Field required"]}}, "request_id": "..."}, "metadata": {"request_id": "..."}}
```

- `code` is always present; clients choose their copy from it.
- `message` is the error's own text only when it is written for the
  client: a `4xx` error, or a `5xx` error meant for clients (planning
  `503`/`504`, `EXECUTION_TIMEOUT`, `RAG_DISABLED`/`RAG_UNAVAILABLE`,
  `INPUT_SCREENING_UNAVAILABLE`). Errors relayed from a model provider or
  another service (`CLIENT_*`) never show their text. Every other error
  gets a generic message for its status, without `details`.
- With `DEBUG` off, a message that would show a URL, host, IP address,
  environment variable name, file path or exception text is replaced the
  same way, as is one whose `details` would show any of these but an
  environment-style name (`details` carry `UPPER_SNAKE` category labels by
  design). The full error is logged with the request ID.
- A `422` from request validation lists each invalid field and its
  messages in `details.fields` (path without `body`/`query`), never the
  submitted values.
- The `/chat/stream` `error` event's `data` is this `error` object.

## Response Codes

| Status | Description                    |
| :----: | ------------------------------ |
| `200`  | Request completed successfully |
| `201`  | Resource created successfully  |
| `204`  | Resource deleted; no body |
| `400`  | Invalid request                |
| `401`  | Missing, invalid or expired bearer token (every endpoint that requires one) |
| `403`  | Authenticated but not permitted (inactive account, deciding another user's approval, or a role that may not use the assistant: `CHAT_NOT_PERMITTED`) |
| `404`  | Resource not found             |
| `409`  | Conflict with the resource's current state (e.g. an approval already decided, a stale settings `version`, a conversation deleted during the turn: `CONVERSATION_DELETED`), or a feature that needs RAG while `rag.enabled=false` (`RAG_DISABLED`) |
| `410`  | Resource no longer available (e.g. an expired approval) |
| `413`  | An uploaded file is over the size limit (`UPLOAD_TOO_LARGE`), or the request would use more tokens than one request may (`REQUEST_TOKEN_QUOTA_EXCEEDED`) |
| `422`  | Request validation failed, too many files uploaded (`TOO_MANY_UPLOADS`), a file of an unsupported type (`UPLOAD_UNSUPPORTED_TYPE`), or a message refused by input screening (`INPUT_REJECTED`) |
| `429`  | Request rate limit (`RATE_LIMIT_EXCEEDED`) or daily/weekly token limit (`USAGE_LIMIT_REACHED`) reached; see `Retry-After` |
| `500`  | Internal server error (generic message; quote `error.request_id`) |
| `502`  | LLM provider error             |
| `503`  | Planning unavailable: every planner provider failed (`PLANNING_UNAVAILABLE`), or, with `routing.provider=local`, the local planning model did (`PLANNING_LOCAL_MODEL_UNAVAILABLE`); retry after the `Retry-After` header. `RAG_UNAVAILABLE`: RAG is on but its models failed to load. `INPUT_SCREENING_UNAVAILABLE`: the input check failed (`Retry-After: 30`). `OUTPUT_SCREENING_UNAVAILABLE`: the harmful-content check couldn't run (`Retry-After: 30`) |
| `504`  | LLM provider timeout, planning didn't finish in time (`PLANNING_TIMEOUT`), or the turn ran out of its time limit (`EXECUTION_TIMEOUT`) |

---

For complete request and response schemas, visit the interactive API documentation:

**http://localhost:8001/docs**
