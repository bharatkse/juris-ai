# Stop outgoing messages

Emails and Slack posts go out through the [MCP gateway](../../services/mcp-gateway/README.md#stopping-sends).
Stopping them never stops reading, and never loses a message: an approved one is
held back as "not sent", and its user can send it later within 24 hours.

## Stop now

```bash
make gateway-sends-block REASON="what happened"     # or /admin/send-switches
make gateway-sends-status                           # repeat until no send is running
```

Sends that had started finish within half a minute. If the command can't use the
database, use the setting instead, which needs none:

```bash
MCP_GATEWAY_BLOCK_WRITES=true make gateway-run
curl -s localhost:8010/health                       # "writes_blocked": true
```

**The setting lasts until the gateway is started without it.** A plain
`make gateway-run` unblocks, so put it in the environment file of the deployment
if the incident lasts.

Allow sends again with `make gateway-sends-allow REASON="..."`.

## Make a backup

The database and the key files, **never in the same place**: with both, the backup
opens everything the keys protect.

```bash
docker exec juris_ai_postgres sh -c 'pg_dump -U "$POSTGRES_USER" -Fc --exclude-table-data=mcp_gateway.vendor_details juris_ai_db' > "$B"
```

`vendor_details` stays out: it holds what Google answered, which must be gone after
30 days, and a backup would keep it.

| File | Lost without it |
|---|---|
| In `docker/mcp-gateway/secrets/`: | |
| `audit_content_keys`, `audit_index_keys`, `audit_chain_keys` | The audit's content, its search, and the proof that nothing was changed |
| `connection_keys` | The Gmail connections: every user connects again |
| `google_client_secret`, `gmail.env` | Nothing for good: both can be made again in the Google project |
| `audit_database_url`, `audit_operator_database_url` | Nothing: delete them and run `make gateway-audit-setup` |
| In the API's secrets and `services/juris-api/.env`: | |
| `compliance_hash_keys`, `purge_chain_keys` | The proof in the compliance and purge records |
| The signing key, `JWT_SECRET_KEY` and the other secrets | Sign-ins and the users' stored provider keys |

Check a copy of the keys before you rely on it: put it in a folder of its own and run
`MCP_GATEWAY_SECRETS_DIR=<folder> make gateway-audit-check-keys`. It opens every
audit record and every Gmail connection.

## Restore a backup

A backup doesn't know what was sent after it was made. Neither do its switches:
if sends were allowed then, they are allowed again after the restore. So use the
setting, and cancel what the backup calls unsent before unblocking.

Keep the current code, even if the backup is older: it brings the old tables up
to date, and only it can block and cancel. Run everything in one terminal, in
this order. `$B` is the backup; the names are those of the local setup.

1. **Block.** Nothing can be sent while the gateway is stopped. The setting then
   holds for every later start in this terminal, until step 6:

   ```bash
   docker stop juris_api; make gateway-stop
   export MCP_GATEWAY_BLOCK_WRITES=true
   ```

2. **Restore** the database, keeping the damaged one under another name. Restore
   the key files too if they changed since the backup.

   ```bash
   docker exec juris_ai_postgres sh -c 'psql -U "$POSTGRES_USER" -d postgres -c "alter database juris_ai_db rename to juris_ai_db_failed"'
   docker exec juris_ai_postgres sh -c 'createdb -U "$POSTGRES_USER" juris_ai_db'
   docker exec -i juris_ai_postgres sh -c 'pg_restore -U "$POSTGRES_USER" -d juris_ai_db --exit-on-error' < "$B"
   ```

3. **Migrate.** Also needed if the backup seems up to date: it does nothing then.
   The API and the gateway stay stopped: their code may need tables that the backup
   doesn't have.

   ```bash
   make gateway-audit-setup
   make alembic-upgrade
   ```

4. **Forget** the Gmail connections and Google's open questions. The backup may hold
   a connection that its user has ended since, or a question that was answered. The
   first command only counts. Users connect again afterwards:

   ```bash
   make gateway-connections-forget
   make gateway-connections-forget-confirm
   ```

   **Cancel** the unsent messages. The first command shows them and changes
   nothing; the second asks for the database name:

   ```bash
   make sends-after-restore
   make sends-after-restore-confirm REASON="restored a backup" WAITING=1
   ```

   Approved messages become "may have been sent", which nothing sends again, and
   their users are told to check. `WAITING=1` also closes cards that still wait
   for a decision: their message may have been approved and sent after the backup,
   and approving the card again would send it twice.
5. **Verify.** No message is left, no problem is reported, and the switches are as
   you want them. They are the backup's: block here what must stay blocked.

   ```bash
   make sends-after-restore                # Approved, not sent: 0
   make gateway-connections-forget         # 0 of each, before anybody connects again
   make gateway-audit-check-keys
   make gateway-audit-verify
   make retention-verify
   make gateway-sends-status
   ```

6. **Unblock.**

   ```bash
   unset MCP_GATEWAY_BLOCK_WRITES
   make gateway-run
   make server-run
   ```

Records made after the backup are gone from the audit too. A head of the chain
kept elsewhere shows that (`make gateway-audit-verify HEAD=...`).

## A leaked signing key

Whoever has the API's signing key can sign approvals. Don't use the normal
rotation, which keeps the old key valid for a while.

1. **Block** with the setting, as above. The gateway keeps fetched keys for up to
   20 minutes; blocked, it sends nothing whatever a token says.
2. **Replace the key.** `make gateway-key` prints a new one. Put it in place of the
   old one, leave the secondary key empty, and restart the API.
3. **Restart the gateway**, still blocked: it forgets the old key.
4. **Check** `/admin/mcp-calls` for calls nobody made, from before the leak on.
5. **Unblock:** `make gateway-run` without the setting.
