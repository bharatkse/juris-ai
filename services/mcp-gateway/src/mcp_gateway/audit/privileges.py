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

DOWNGRADE = (
    f"DROP TRIGGER audit_records_append_only ON {SCHEMA}.audit_records",
    f"DROP FUNCTION {SCHEMA}.refuse_record_change()",
    f"REVOKE USAGE ON SCHEMA {SCHEMA} FROM {WRITER_ROLE}, {OPERATOR_ROLE}",
)
