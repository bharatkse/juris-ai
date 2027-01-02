"""
Who may do what with the audit tables, and the trigger that keeps records
as they were written. The first revision is generated with this SQL
(migrations/env.py); a later change needs its own statements in a new
revision.

- The writer is what the gateway saves calls as. It can add records and read
  only what it needs to add the next one, so a flaw in the call path can't
  read, change or remove anything.
- The operator reads, rotates keys and erases. It can't change or remove a
  record either.

Both roles are created by scripts/setup_audit_roles.sh.
"""

from __future__ import annotations

from mcp_gateway.audit.tables import SCHEMA

WRITER_ROLE = "mcp_gateway_writer"
OPERATOR_ROLE = "mcp_gateway_operator"

UPGRADE = (
    f"GRANT USAGE ON SCHEMA {SCHEMA} TO {WRITER_ROLE}, {OPERATOR_ROLE}",
    f"GRANT INSERT ON {SCHEMA}.audit_records, {SCHEMA}.audit_record_keys,"
    f" {SCHEMA}.audit_record_index TO {WRITER_ROLE}, {OPERATOR_ROLE}",
    f"GRANT SELECT (id, sequence, mac) ON {SCHEMA}.audit_records TO {WRITER_ROLE}",
    f"GRANT SELECT ON {SCHEMA}.audit_records, {SCHEMA}.audit_record_keys,"
    f" {SCHEMA}.audit_record_index TO {OPERATOR_ROLE}",
    f"GRANT UPDATE (key_id, wrapped_key) ON {SCHEMA}.audit_record_keys TO {OPERATOR_ROLE}",
    f"GRANT DELETE ON {SCHEMA}.audit_record_keys, {SCHEMA}.audit_record_index TO {OPERATOR_ROLE}",
    f"CREATE FUNCTION {SCHEMA}.refuse_record_change() RETURNS trigger LANGUAGE plpgsql AS $$"
    " BEGIN RAISE EXCEPTION 'audit records are never changed or removed'; END $$",
    # The owner and superusers are not bound by grants.
    "CREATE TRIGGER audit_records_append_only BEFORE UPDATE OR DELETE OR TRUNCATE"
    f" ON {SCHEMA}.audit_records FOR EACH STATEMENT"
    f" EXECUTE FUNCTION {SCHEMA}.refuse_record_change()",
)

# Of approval_uses (sends/tables.py), in the revision that creates it. The
# writer claims and releases; it can't remove a use, so it can't free one that
# may have sent. The operator removes old ones.
SENDS_UPGRADE = (
    f"GRANT INSERT ON {SCHEMA}.approval_uses TO {WRITER_ROLE}",
    f"GRANT SELECT (token_id, state) ON {SCHEMA}.approval_uses TO {WRITER_ROLE}",
    f"GRANT UPDATE (state, finished_at) ON {SCHEMA}.approval_uses TO {WRITER_ROLE}",
    f"GRANT SELECT, DELETE ON {SCHEMA}.approval_uses TO {OPERATOR_ROLE}",
)

# Of send_switches, in the revision that creates it. The call path only reads it.
SWITCHES_UPGRADE = (
    f"GRANT SELECT (server, tool, blocked) ON {SCHEMA}.send_switches TO {WRITER_ROLE}",
    f"GRANT SELECT, INSERT, UPDATE ON {SCHEMA}.send_switches TO {OPERATOR_ROLE}",
)

# Two more states of a claim (sends/tables.py), which Alembic doesn't see. Going
# back, an email the user hadn't allowed was never sent, and one being confirmed
# may have been.
CLAIM_STATES_UPGRADE = (
    f"ALTER TABLE {SCHEMA}.approval_uses DROP CONSTRAINT ck_approval_uses_state",
    f"ALTER TABLE {SCHEMA}.approval_uses ADD CONSTRAINT ck_approval_uses_state"
    " CHECK (state IN ('open', 'waiting', 'confirming', 'used', 'released'))",
)
CLAIM_STATES_DOWNGRADE = (
    f"UPDATE {SCHEMA}.approval_uses SET state = 'released', finished_at = now()"
    " WHERE state = 'waiting'",
    f"UPDATE {SCHEMA}.approval_uses SET state = 'open' WHERE state = 'confirming'",
    f"ALTER TABLE {SCHEMA}.approval_uses DROP CONSTRAINT ck_approval_uses_state",
    f"ALTER TABLE {SCHEMA}.approval_uses ADD CONSTRAINT ck_approval_uses_state"
    " CHECK (state IN ('open', 'used', 'released'))",
    f"REVOKE SELECT (approval_id) ON {SCHEMA}.approval_uses FROM {WRITER_ROLE}",
    f"REVOKE UPDATE ON {SCHEMA}.approval_uses FROM {OPERATOR_ROLE}",
)

# Of the connections' tables (connections/tables.py), in the revision that creates them. The
# call path reads a token and ends a connection that the vendor has ended; it can't
# make one. The operator connects, disconnects and cleans up.
CONNECTIONS_UPGRADE = (
    f"GRANT SELECT (approval_id), UPDATE (confirmed_at) ON {SCHEMA}.approval_uses"
    f" TO {WRITER_ROLE}",
    f"GRANT UPDATE ON {SCHEMA}.approval_uses TO {OPERATOR_ROLE}",
    f"GRANT SELECT ON {SCHEMA}.vendor_connections TO {WRITER_ROLE}",
    "GRANT UPDATE (state, subject, address, ciphertext, content_version, key_id, wrapped_key)"
    f" ON {SCHEMA}.vendor_connections TO {WRITER_ROLE}",
    f"GRANT SELECT, INSERT, DELETE ON {SCHEMA}.open_questions TO {WRITER_ROLE}",
    f"GRANT SELECT, INSERT, UPDATE, DELETE ON {SCHEMA}.vendor_requests TO {WRITER_ROLE}",
    f"GRANT INSERT, DELETE ON {SCHEMA}.vendor_details TO {WRITER_ROLE}",
    f"GRANT SELECT (user_id) ON {SCHEMA}.vendor_details TO {WRITER_ROLE}",
    f"GRANT SELECT, INSERT, UPDATE, DELETE ON {SCHEMA}.vendor_connections,"
    f" {SCHEMA}.connection_flows, {SCHEMA}.open_questions, {SCHEMA}.vendor_details,"
    f" {SCHEMA}.vendor_requests TO {OPERATOR_ROLE}",
)

# In the revision that adds the integration to them: ending a connection deletes
# the details of that integration only.
INTEGRATION_UPGRADE = (f"GRANT SELECT (integration) ON {SCHEMA}.vendor_details TO {WRITER_ROLE}",)

DOWNGRADE = (
    f"DROP TRIGGER audit_records_append_only ON {SCHEMA}.audit_records",
    f"DROP FUNCTION {SCHEMA}.refuse_record_change()",
    f"REVOKE USAGE ON SCHEMA {SCHEMA} FROM {WRITER_ROLE}, {OPERATOR_ROLE}",
)
