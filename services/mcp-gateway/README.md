# MCP gateway

Every remote MCP tool call from Juris-AI is meant to pass through this
service: `juris-api (MCP client) → mcp-gateway → MCP server`. It decides who
is calling, whether the tool is one we registered and still the one we
reviewed, and then makes the call.

It imports nothing from the backend and talks to it only over HTTP. Both use the
access policy in [`packages/authz`](../../packages/authz/README.md). **Deploy the
two together when the policy changes**: until their versions agree, this service
refuses the API's calls and the API stops offering the tools (`policy_mismatch`
in its health).

Registered are `sandbox-messaging` (`services/mcp-sandbox-messaging`), which
delivers to nobody, and `google-gmail`, Google's own server, off until it is
[set up](#gmail).

## What happens to a request

`POST /servers/{server}/mcp`:

| Step | Refused with |
|---|---|
| Bearer token: ES256, `iss`, `aud=mcp-gateway`, `exp`, at most 5 minutes long, with `role`, `agent` and `policy_version` | 401, pointing to the metadata document |
| Signing keys can't be fetched and none is cached | 503 |
| `MCP-Protocol-Version` is exactly `2026-07-28` | 400, `-32020` (missing) or `-32022` (other) |
| Server is in `registry/servers.yaml` | 404 |
| The token's `policy_version` is ours | 409, `policy_version_mismatch` |
| `Mcp-Method` and `Mcp-Name` match the body (checked by the SDK) | 400, `-32020` |
| Tool is registered | `unknown_tool` |
| Caller may run it: the access policy allows it for the token's role and agent; writes only on a sandbox server or one named in `ENABLED_SERVERS`, sandbox servers never in production | `not_authorized` |
| A write has the user's approval for exactly this call ([below](#approvals)) | `approval_missing`, `approval_mismatch` |
| The tool's live name, description and schemas match the pinned hash | `tool_quarantined` |
| Sends are not switched off ([below](#stopping-sends)) | `sends_blocked` |
| The approval was not used before | `approval_used`, or `approval_unavailable` if that can't be checked |

Role and agent come only from the signed token, never from headers, arguments or
`_meta`. `tools/list` shows only the tools the caller may run, and each call is
checked again.

Conditions only the API can check (`api_only` in `policy.yaml`: the messaging and
web research flags) don't decide here. They are logged with each decision
(`not_evaluated`, next to `rule`); the API has checked them before it calls.

Older protocol versions are refused because the SDK does not compare
`Mcp-Name` with the body for them, so a forged name would get through. Servers
*behind* the gateway may still use an older version.

## What a failed call says

`error.data` holds an `outcome`, which a client acts on, and a `reason` for
people (`errors.py`):

| `outcome` | Meaning | Reasons |
|---|---|---|
| `not_sent` | Refused, or failed before it reached the server | the ones above except `approval_used`, `upstream_unavailable` |
| `failed` | The server has no such method, or a read ran out of retries (`MCP_GATEWAY_UPSTREAM_READ_RETRIES`) | `upstream_rejected`, `upstream_timeout` |
| `unknown` | A write was sent and nothing confirms its result. It may have run, so nobody retries it: not the gateway, the API client or the agent | `outcome_unknown`; `approval_used`: this request sent nothing, but the one that used the approval may have |

Once a write is sent, only a success or the server's own "method not found"
settles it. Everything else is `unknown`: any 5xx, a 429 or other 4xx, a
redirect, an empty, malformed or cut-off answer, any other JSON-RPC error, and a
result with `isError`, which a tool can return after it acted. An error result
of a read is passed on as it is.

An error answered before a call reaches the pipeline (401, 503, a header
mismatch) has the header `mcp-gateway-outcome: not_sent` instead, whatever its
body.

`tools/list` marks each tool `read` or `write` in `_meta["juris-ai/access"]`. A
client that loses its connection to the gateway during a call needs it: only a
write may have changed something.

## Approvals

A write runs only with the approval of the user it is made for. The API signs it
into the token of that one call: the approval's ID, the server, the tool and a
hash of the arguments (`arguments_hash()` in `packages/crypto`). The gateway
compares all of them with the call. A read needs none and uses none.

An approval sends once, whatever number of tokens is issued for it. The gateway
claims it in the table `approval_uses` and commits that before it calls the
server:

- A finished or `unknown` send uses the approval up for good. So does a gateway
  that stops in between.
- Only a proven `not_sent` releases it, and then only for a new token.
- If the table can't be read or written, nothing is sent.

A row holds IDs, a state and two times: never the arguments or a hash of them.
Rows are deleted 8 days after the claim. That is longer than the API lets a
message be retried (`HITL_SEND_WINDOW_HOURS`: 24 hours, at most 7 days), and a
token lives for minutes.

## Integrations

| Word | Means | Here |
|---|---|---|
| Integration | A service we support and have built for: `gmail` | A package in `vendors/`, named by its server in `registry/servers.yaml` |
| Connection | One user's own link to an integration | A row; `connections/` handles them for all integrations |
| Vendor | The company behind it: Google | `vendors/google/` has what its integrations share |

We don't say "connector" (the same as an integration) or "plugin" (somebody else's
code, added to a running system: there is none).

**Connecting** (`/connections` for all, `/connections/{integration}` for one; only for
the API's tokens with the audience `mcp-gateway-connections` and a role that allows
`send`). The user signs in at the vendor with exactly the integration's permissions;
more than those is refused and given back. The refresh token is stored encrypted with
a key of its own, for this user and this integration, and no token leaves this
service. Each connecting makes a new connection ID.

- A user has one connection per integration. Connecting, ending or using up the
  requests of one leaves the others alone.
- The vendor ended it: the token is deleted and the user connects again. Any other
  failure of the vendor's token service keeps the connection.
- Disconnecting deletes the connection, its open questions and the vendor's stored
  details, then revokes the token. A message the vendor may have accepted stays
  `unknown`.

### Adding an integration

Nothing in `connections/`, `pipeline/`, `api/` or the tables changes:

1. A package in `vendors/<vendor>/<name>/` with a `SignIn` and a `CallHandler`
   (`connections/integration.py` says what each must do) and a function that builds
   them. Google's sign-in, client and tool check can be used again.
2. A line in `vendors/__init__.py`, and its settings in `config.py`.
3. Its server in `registry/servers.yaml` with `integration: <name>`, its tools in the
   access policy. Only tools that write: nothing screens what a vendor's server returns.
4. In the web client its texts (`src/features/integrations/catalog.ts`). The callback
   address is `/api/connections/<name>/callback`.

`tests/test_integrations.py` does this with a made-up one.

## Gmail

An email goes out from the user's own Gmail account, through Google's MCP server
(`gmailmcp.googleapis.com`), at most once. Setup: [connect Gmail](../../docs/runbooks/connect-gmail.md).
Only its tool `send_message` exists for us, pinned like every other.

The user [connects](#integrations) with permission to send and to see the address,
nothing else. Google has ended a connection only if it says `invalid_grant`.

**Sending takes two calls.** Google asks the user to confirm a message to someone
else, and only the user may answer (`/confirmations/{approval_id}`).

| | Claim | Outcome |
|---|---|---|
| First call: Google asks | `waiting` | `needs_confirmation` |
| First call: a message ID. Google didn't ask | `used` | `sent` |
| The user declines, or 24 hours pass | `released`, no second call | `not_sent` |
| The user allows: saved first, only once | `confirming` | |
| Second call: a message ID | `used` | `sent` |
| Second call: Google asks again | `released` | `not_sent` |
| Either call: a refusal Google documents as "not run" | `released` | `not_sent` |
| Either call: anything else, or this service stopped | stays | `unknown`, never again |

Checked before the first call, and most of it again before the second:

- The approval names the connection and its address (as a keyed hash). If either
  changed: `connection_changed`.
- Exactly one `to`, no other fields than `to`, `subject` and `body`, every address
  plain and in `RECIPIENT_ALLOWLIST`. No list: nobody can be written to. Copies
  (cc, bcc) are refused: how Google shows them hasn't been recorded.
- Not to the user's own address: Google sends that without asking.
- `GOOGLE_REQUEST_BUDGET` requests in any 24 hours, over all processes, counted in
  the database before each request. Both calls are reserved before the first.
  `vendor_day_limit` says when to try again.

Google's question must show exactly the approved message. Otherwise it is refused
(`confirmation_mismatch`) and logged as an error.

**What is kept of Google's answers.** In the audit only our own outcome. Its text
goes encrypted to `vendor_details` for support, is erased after 21 days and with the
connection, and is left out of [backups](../../docs/runbooks/stop-sends.md#make-a-backup).

## Stopping sends

| How | Stops | Use it |
|---|---|---|
| The switches: [`/admin/send-switches`](../juris-api/docs/api.md#send-switches), or `make gateway-sends-block` without the API | All sends, a server's, or a tool's | Day to day |
| `MCP_GATEWAY_BLOCK_WRITES=true` and a restart | Every write, whatever the switches say and without asking the database | [Restoring a backup](../../docs/runbooks/stop-sends.md#restore-a-backup), [a leaked key](../../docs/runbooks/stop-sends.md#a-leaked-signing-key) |

Reads go on. A blocked message is `not_sent`, and its approval stays unused.

```bash
make gateway-sends-status
make gateway-sends-block REASON="..." [SERVER=... [TOOL=...]]
make gateway-sends-allow REASON="..." [SERVER=... [TOOL=...]]
```

- The switches are in the table `send_switches` and are read in the transaction
  that claims the approval. A change waits for claims that are under way, and
  holds for every gateway process once it is answered.
- **Sends that started before a change finish.** The answer says how many still
  run; each takes 27 seconds at most. A question
  Google asked isn't a running send; "Allow once" is refused while sends are off.
- **Everything is blocked until sends are switched on once**, so also after the
  first upgrade: `make gateway-sends-allow`. The same holds if that row is lost,
  and nothing is sent if the switches can't be read.
- Every change needs a reason and is recorded in the audit, in one transaction
  with the change: `switch`, with `blocked` or `allowed`, the scope and who in the
  clear, the reason encrypted. The command records `command:<name>`.
- `GET /health` shows `writes_blocked`, which is the setting, not the switches.

## Audit

Every call, also one to a server or tool we don't know, is recorded twice in the
database schema `mcp_gateway`: `received` before anything is decided, and its outcome
(`finished`, or `refused`). A call that can't be recorded first is not made:

| What fails | Reads | Writes |
|---|---|---|
| The database | Recorded in the outbox, an encrypted queue on disk, and made | Refused |
| The outbox too | Refused | Refused |
| Only when the outcome is saved, neither works | The caller gets the true result, the health state is `failing`, and new writes are refused until the outcome is saved | same |

The outbox is replayed every few seconds, also after a crash and by several
gateway processes at once; nothing is recorded twice. A record keeps both the
time of the event and the time it was recorded.

**What is stored.** User, role, agent, server, tool, rule, outcome, reason and
latency in the clear. Arguments, and the results of writes, encrypted with a key
of their own per record (`packages/crypto`). What a read returned is not kept.
Recipients can be searched through a keyed hash.

**The chain.** Each record's MAC covers the record and the one before it, so a
changed, removed or moved record shows. The writer's role can only add records;
erasing uses a second role.

```bash
make gateway-audit-verify [HEAD=<sequence>:<mac>]  # the chain; lists calls without an outcome
make gateway-audit-check-keys                      # do the loaded keys open every record
```

`verify` prints the head. Keep it apart from the database and pass it next time:
records cut off at the end are found only that way. A call without an outcome
is listed but is no error: the gateway stopped during it, or its outcome was
lost. A write among them may have been made.

**Erasing.** `AUDIT_RETENTION_DAYS` (30) after a call was received, its content,
index entries and outbox copies are erased, for both of its records together.
The metadata and the chain stay, and a copy replayed late doesn't bring content
back. **Backups keep it until they expire.** `GET /health` reports `audit.state`
(`ok`, `degraded`, `failing`) and `audit.retention_days`, which is null when
erasing hasn't completed for a day. The API promises no deletion date for a chat
if this is longer than `CONVERSATION_PURGE_DAYS`, or unknown.

**Reading.** Only through the API, by an admin (`read_audit` in the access
policy): [`/admin/mcp-calls`](../juris-api/docs/api.md#audit-of-tool-calls).
Opening a call or searching by recipient needs a reason and is itself recorded,
before anything opens. The gateway's own routes for it (`/audit/calls`) accept
only the API's tokens with the audience `mcp-gateway-audit`.

**What the chain doesn't show**

- Records cut off at the end, without a head kept elsewhere.
- Changes to the search index and the wrapped data keys: they must be erasable,
  so they are not part of the chain.
- Forgery by someone with both the chain key and write access to the database.

### Set it up

```bash
make gateway-audit-setup    # keys, two database roles, tables; keeps what exists
```

Run it before the first `gateway-run` and after an update with a new revision.
It writes six files to `docker/mcp-gateway/secrets/` (ignored by git). The
gateway doesn't start without them (`connection_keys` only with Gmail), or if two of the keys are equal. There are
no default keys.

**Back up the key files apart from the database.** Without them its records
can't be read; next to it they protect nothing. After restoring either, run
`make gateway-audit-check-keys`.

### Rotate an audit key

A key file has one key per line, the first one active. `make crypto-new-key
KEY_ID=<name>` prints a line.

| Key | Steps |
|---|---|
| `audit_content_keys`, `audit_index_keys` | Put the new key first, restart, run `make gateway-audit-rotate`. Remove the old key once that reports it is no longer used, and once no backup you may restore needs it |
| `connection_keys` | Put the new key first, restart, run `make gateway-connections-rotate`, then remove the old key. Lost, every user connects again |
| `audit_chain_keys` | Put the new key first and restart. **Keep the old one for as long as its records exist**: the chain is verified across the change with both |

## What is never passed on

The caller's token, headers and `_meta` are never sent on. Redirects from an
upstream server are not followed, and every outgoing request is checked against
`MCP_GATEWAY_EGRESS_ALLOWLIST`.

Other routes: `GET /health` (shows which servers are available, the state of
the audit and `writes_blocked`; none of it makes the gateway unhealthy),
`/connections` and `/confirmations/{approval_id}` ([above](#integrations)), `/send-switches` (only for the API's tokens with the audience
`mcp-gateway-switches` and a role that allows `manage_sends`) and
`GET /.well-known/oauth-protected-resource/servers/{server}/mcp` (RFC 9728).

**There is no OAuth login yet.** The metadata document names no authorization
server, because tokens come only from juris-api. External clients with OAuth
2.1 and PKCE are Phase 6.

## Settings

Environment variables, prefix `MCP_GATEWAY_` (`config.py`). Start-up fails on
a missing required value.

| Variable | Default | |
|---|---|---|
| `ENVIRONMENT` | required | `development`, `testing`, `staging`, `production` |
| `JWKS_URL` | required | `http://api:8000/api/v1/.well-known/jwks.json` |
| `EGRESS_ALLOWLIST` | empty: nothing | Origins, comma separated. Must cover every registered server |
| `UPSTREAM_URLS` | `{}` | Per-environment addresses, `{"sandbox-messaging": "http://…/mcp"}` |
| `PUBLIC_URL` | `http://localhost:8010` | Used in the metadata links |
| `ISSUER`, `AUDIENCE` | `juris-api`, `mcp-gateway` | Expected in tokens |
| `JWKS_TTL_S`, `JWKS_MAX_STALE_S`, `JWKS_MIN_REFETCH_S` | 300, 900, 30 | Key cache; the last one limits refetches for unknown key ids |
| `UPSTREAM_CONNECT_TIMEOUT_S`, `UPSTREAM_CALL_TIMEOUT_S` | 5, 20 | |
| `UPSTREAM_READ_RETRIES` | 1 | Reads only |
| `TOOL_CACHE_TTL_S`, `TOOL_CACHE_FAILURE_TTL_S` | 30, 5 | How long a live tool list, or a failure to get one, is trusted |
| `BLOCK_WRITES` | `false` | Refuses every write ([above](#stopping-sends)) |
| `ENABLED_SERVERS` | empty | Real servers that may be written to, comma separated: `google-gmail` |
| `RECIPIENT_ALLOWLIST` | empty: nobody | Whole addresses a real server may send to, comma separated |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET_FILE`, `GOOGLE_REDIRECT_URI`, `CONNECTION_KEYS_FILE` | required with `google-gmail` | |
| `GOOGLE_REQUEST_BUDGET` | 4500 | Per 24 hours, with an alert at 80 % |
| `GOOGLE_TOOL_CACHE_TTL_S`, `GOOGLE_TIMEOUT_S` | 3600, 10 | The second is for Google's sign-in service |
| `AUDIT_DATABASE_URL_FILE`, `AUDIT_OPERATOR_DATABASE_URL_FILE` | required | Files with the two roles' URLs |
| `AUDIT_CONTENT_KEYS_FILE`, `AUDIT_INDEX_KEYS_FILE`, `AUDIT_CHAIN_KEYS_FILE` | required | Key files. All three must differ |
| `AUDIT_OUTBOX_DIR`, `AUDIT_OUTBOX_MAX_MB` | required, 64 | On a volume: losing it loses the records in it |
| `AUDIT_RETENTION_DAYS`, `AUDIT_ERASE_INTERVAL_S` | 30, 3600 | |
| `AUDIT_SAVE_TIMEOUT_S`, `AUDIT_REPLAY_INTERVAL_S` | 2, 5 | |
| `AUDIT_MAX_CONTENT_KB` | 1024 | Larger content is not stored, and the record says so |
| `LOG_LEVEL` | `INFO` | The SDK and HTTP loggers stay at WARNING: at DEBUG they print messages |

The five audit files can also be given as variables without `_FILE`, in
development and testing only.

## Run it

```bash
make gateway-audit-setup                     # once: keys, database roles, tables
docker compose -f docker/development/docker-compose-messaging-test.yml \
  --profile messaging-test up -d --build     # the sandbox server and Mailpit
make gateway-run                             # http://localhost:8010/health
```

The API and the gateway can start in either order. The gateway fetches the
API's keys with the first call, and the API checks every 15 seconds whether the
gateway is there (`mcp_gateway` in `GET /api/v1/health`).

Then turn it on for the API, in `services/juris-api/.env`, and restart the API:

```bash
MCP_GATEWAY_ENABLED=true
MCP_GATEWAY_URL=http://mcp-gateway:8010
MCP_GATEWAY_ROUTES={"gmail": "sandbox-messaging"}
MCP_GATEWAY_SIGNING_KEY=…                    # the line `make gateway-key` prints
```

and let sends out once: `make gateway-sends-allow REASON="..."`.

Mail the app sends now goes to Mailpit (<http://localhost:8025>) and never to
the real recipient. The API's side is described in
[`configuration.md`](../juris-api/docs/configuration.md#mcp-gateway).

## Register a server or tool

1. Print the hashes, from this directory:
   `PYTHONPATH=src ../../.venv/bin/python -m mcp_gateway.registry.schema_hash <url>`.
2. Read each tool's description and schemas: the model will see them.
3. Add the entry to `registry/servers.yaml` with `sandbox`, `internal` and,
   per tool, `access`. We decide read or write; leave it out and it is a write.
4. Add its origin to `MCP_GATEWAY_EGRESS_ALLOWLIST`.
5. Map each tool under `mcp` in `packages/authz` `policy.yaml`. The gateway
   doesn't start if the two files disagree.

A changed tool is quarantined within `TOOL_CACHE_TTL_S` and logged with its new
hash. Review it again before updating the pin. Changing a sandbox tool in
`services/mcp-sandbox-messaging/server.py` needs its pin updated too.

## Rotate the signing key

Two keys can be active at once.

For a leaked key use [the runbook](../../docs/runbooks/stop-sends.md#a-leaked-signing-key)
instead: these steps keep the old key valid for a while. In staging and production
the keys are files (`MCP_GATEWAY_SIGNING_KEY_FILE`, `MCP_GATEWAY_SECONDARY_KEY_FILE`).

1. Put the new key in `MCP_GATEWAY_SECONDARY_KEY` and restart the API. It is
   published but not used.
2. After `JWKS_TTL_S` (5 minutes), swap the two values and restart.
3. After another 5 minutes, remove the old key.

## Develop

`make gateway-lint gateway-lint-imports gateway-type-check gateway-test` (also
part of `make lint`, `type-check`, `test-unit` and `test`). The tests need Docker:
the audit's run on a Postgres container of their own. After a change of
`audit/tables.py`, `sends/tables.py` or `connections/tables.py`: `make gateway-alembic-revision msg="..."`. They use the shared
root `.venv`. CI installs this project from its own lock
(`.github/workflows/mcp-gateway.yaml`). The flow from the API through the
gateway to the sandbox is `services/juris-api/tests/e2e/test_mcp_gateway.py`.

`mcp` is pinned to an exact version because the header checks above live in
it. Read its source again before moving the pin.

Layers, enforced by import-linter: `api/` (HTTP) → `pipeline/` (authenticate,
authorize, approve, proxy) and `vendors/` (one package per integration), which don't
import each other → `connections/` → `sends/` (used approvals, switches) → `upstream/`
(outbound calls) and `audit/` → `registry/`.
