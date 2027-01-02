# Connect Gmail

Emails then go out from each user's own Gmail account, through the
[MCP gateway](../../services/mcp-gateway/README.md#gmail) and Google's MCP server.
Every email needs two decisions by its user: our card, then Google's own question.

Commands run from the repository root. The names are those of the local setup.

## 1. Google, once

Use Google's free tier. No billing account is needed.

1. Sign in to Google with the account that will send. A personal project works only
   for the account that made it, and can't be changed to another kind later.
2. Open the
   [personal setup](https://console.cloud.google.com/auth/overview/personal?apis=ws,wsmcp&clientType=web&isAgent=true)
   and create a project, or choose the one you have.
3. **Application type**: Web application.
4. **Authorized redirect URIs**: the web client's address and
   `/api/connections/gmail/callback`, here
   `http://localhost:3100/api/connections/gmail/callback`.
5. Leave **Use this client for an AI-powered agent** selected.
6. Copy the client ID and the client secret.

Other people can connect only with an External project that has passed Google's
review, or an Internal one if everybody is in the same Workspace organization.

## 2. The gateway

```bash
make gateway-audit-setup        # makes connection_keys if it isn't there; see "Upgrade" for a database in use
```

Two more files in `docker/mcp-gateway/secrets/`, readable only by you. Once the first
one exists, `make` starts the gateway with Gmail.

`google_client_secret` holds the client secret and nothing else. Type it into an
editor: on a command line it would stay in the shell's history.

`gmail.env`:

```bash
MCP_GATEWAY_ENABLED_SERVERS=google-gmail
MCP_GATEWAY_GOOGLE_CLIENT_ID=<client ID>
MCP_GATEWAY_GOOGLE_REDIRECT_URI=http://localhost:3100/api/connections/gmail/callback
MCP_GATEWAY_RECIPIENT_ALLOWLIST=<address>,<address>
```

Nobody can be written to who isn't in `RECIPIENT_ALLOWLIST`: whole addresses, no
domains. Start with one that you can read, and not the sending account's own.

## 3. The API

In `services/juris-api/.env`, next to the
[gateway's settings](../../services/mcp-gateway/README.md#run-it):

```bash
ENABLE_MESSAGING_TOOLS=true
MCP_GATEWAY_ROUTES={"gmail": "google-gmail"}
```

```bash
make gateway-run
make server-run
curl -s localhost:8001/api/v1/health            # mcp_gateway: gmail "ready"
make gateway-sends-status                       # are sends allowed?
```

## 4. Connect and send

1. In the web client: **Settings > Integrations > Connect Gmail**. Sign in at Google
   and allow sending. Nothing else is asked for.
2. Ask for an email in a chat. Check the sender, the recipient and the text on the
   card, and approve.
3. Google's question appears on the card. **Allow once** sends the email.
4. Look in the recipient's inbox: exactly one.

"May have been sent" on a card means that nobody knows. Look in the Sent folder
first. It is never sent again by itself.

## If it doesn't work

| On the page or the card | Cause |
|---|---|
| Sending (from Gmail) isn't set up | The route, `gmail.env` or the client secret is missing, or the gateway is down (`make gateway-logs`) |
| This address isn't on the list | The address isn't in `RECIPIENT_ALLOWLIST`. Change the file, then `make gateway-run` |
| Your Gmail connection has ended | Access removed at Google, password changed, or unused for six months |
| The limit on requests to Google is reached | `GOOGLE_REQUEST_BUDGET`; the card says when there is room again |
| An administrator has paused sending | `make gateway-sends-status` |
| `tool_quarantined` in the gateway's log | Google changed its tool. Nothing is sent until it is [reviewed and pinned again](../../services/mcp-gateway/README.md#register-a-server-or-tool) |

To end all use of Gmail: `make gateway-sends-block SERVER=google-gmail REASON="..."`.
Each user can disconnect in the settings, and remove the access in their
[Google account](https://myaccount.google.com/connections).

## Upgrade

From a version without Gmail connections. The API and the gateway have a common
access policy, which changed: deploy both together. Until both run, the API shows
the route as `policy_mismatch` and nothing is sent.

Before you start:

- Gmail and Slack servers can no longer be called directly. `MCP_GMAIL_SERVER_URL`,
  `MCP_SLACK_SERVER_URL` and `MCP_DIRECT_SEND_ORIGINS` are ignored: without a
  route in `MCP_GATEWAY_ROUTES` nothing is sent. The API's log names those still set
  at startup, without their values; remove them from `services/juris-api/.env`.
- Approving needs `draft_fingerprint`. Update other clients than ours first
  ([api.md](../../services/juris-api/docs/api.md#approvals)).
- [Make a backup](stop-sends.md#make-a-backup).

**From step 1 to step 4 the API and the gateway stay stopped.** The new code needs the
new tables: started before them, it fails on every chat and approval.

1. **Block and stop**, as for a [restore](stop-sends.md#restore-a-backup). The API
   reloads when its code changes, so stop it before you touch the code:

   ```bash
   make gateway-sends-block REASON="upgrade"
   make gateway-sends-status                    # repeat until no send is running
   docker stop juris_api; make gateway-stop
   ```

2. **Update** the code. Start nothing.

3. **Update the tables** of both. The first command also makes `connection_keys`:
   [back it up](stop-sends.md#make-a-backup). The second runs in a container of its
   own, which ends with it.

   ```bash
   make gateway-audit-setup
   make alembic-upgrade
   docker ps --filter name=juris_api --filter name=juris_ai_mcp_gateway    # none
   ```

   If one of them fails, start nothing: put it right and run it again, or go back to
   the old code ("Rollback").

4. **Start, check**, then let sends out:

   ```bash
   make gateway-run
   make server-run
   until curl -sf localhost:8001/api/v1/health >/dev/null; do sleep 2; done
   curl -s localhost:8001/api/v1/health         # the routes are "ready"
   make gateway-audit-check-keys
   make gateway-audit-verify
   make gateway-sends-allow REASON="upgrade done"
   ```

**Rollback.** Block and stop as in step 1, then start the version before for both
services. **Leave the database as it is**: the older version works with the new
tables, and an email that waited for Google's question is never sent. That version shows it
as "may have been sent", since it doesn't know the question. Going
back to an older database would forget what was sent since, so do that only by the
[restore steps](stop-sends.md#restore-a-backup).
