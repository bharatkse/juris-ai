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

## Restore a backup

A backup doesn't know what was sent after it was made. Neither do its switches:
if sends were allowed then, they are allowed again after the restore. So use the
setting, and cancel what the backup calls unsent before unblocking.

1. **Block.** Stop the API, then `MCP_GATEWAY_BLOCK_WRITES=true make gateway-run`.
   Check `writes_blocked` in its health.
2. **Restore** the database. Restore the key files too if they changed since, then
   `make gateway-audit-check-keys`.
3. **Cancel.** The first command shows what would be cancelled and changes nothing:

   ```bash
   make sends-after-restore
   make sends-after-restore-confirm REASON="restored the backup of ..." WAITING=1
   ```

   Approved messages become "may have been sent", which nothing sends again, and
   their users are told to check. `WAITING=1` also closes cards that still wait
   for a decision: their message may have been approved and sent after the backup,
   and approving the card again would send it twice.
4. **Verify.** `make sends-after-restore` shows none, `make gateway-audit-verify`
   and `make retention-verify` report no problem, `make gateway-sends-status` shows
   the switches you want.
5. **Unblock.** Start the API, then `make gateway-run` without the setting.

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
