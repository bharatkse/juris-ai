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

**Status: Phase 2.** Only `sandbox-messaging` (`services/mcp-sandbox-messaging`)
is registered. Real Gmail and Slack servers are still called directly by the
API.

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
| Caller may run it: the access policy allows it for the token's role and agent; writes only on a sandbox server, sandbox servers never in production | `not_authorized` |
| The tool's live name, description and schemas match the pinned hash | `tool_quarantined` |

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
| `not_sent` | Refused, or failed before it reached the server | the ones above, `upstream_unavailable` |
| `failed` | The server has no such method, or a read ran out of retries (`MCP_GATEWAY_UPSTREAM_READ_RETRIES`) | `upstream_rejected`, `upstream_timeout` |
| `unknown` | A write was sent and nothing confirms its result. It may have run, so nobody retries it: not the gateway, the API client or the agent | `outcome_unknown` |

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

## What is never passed on

The caller's token, headers and `_meta` are never sent on. Redirects from an
upstream server are not followed, and every outgoing request is checked against
`MCP_GATEWAY_EGRESS_ALLOWLIST`.

Other routes: `GET /health` (shows which servers are available; one being down
does not make the gateway unhealthy) and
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
| `LOG_LEVEL` | `INFO` | The SDK and HTTP loggers stay at WARNING: at DEBUG they print messages |

## Run it

```bash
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

1. Put the new key in `MCP_GATEWAY_SECONDARY_KEY` and restart the API. It is
   published but not used.
2. After `JWKS_TTL_S` (5 minutes), swap the two values and restart.
3. After another 5 minutes, remove the old key.

## Develop

`make gateway-lint gateway-lint-imports gateway-type-check gateway-test` (also
part of `make lint`, `type-check`, `test-unit` and `test`). They use the shared
root `.venv`. CI installs this project from its own lock
(`.github/workflows/mcp-gateway.yaml`). The flow from the API through the
gateway to the sandbox is `services/juris-api/tests/e2e/test_mcp_gateway.py`.

`mcp` is pinned to an exact version because the header checks above live in
it. Read its source again before moving the pin.

Layers, enforced by import-linter: `api/` (HTTP) → `pipeline/` (authenticate,
authorize, proxy) → `upstream/` (outbound calls) → `registry/`.
