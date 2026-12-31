"""
Who may do what with retention_records: rows are added and read, nothing else.
env.py puts this SQL into the revision that creates the table; a later change
needs its own statements in a new revision.
"""

from __future__ import annotations

TABLE = "retention_records"

UPGRADE = (
    # Every role but the owner, whatever the app's is called: new tables get
    # the default privileges set at role creation.
    f"""
DO $$ DECLARE grantee text; BEGIN
  FOR grantee IN
    SELECT DISTINCT a.grantee::regrole::text FROM pg_class c, aclexplode(c.relacl) a
    WHERE c.oid = '{TABLE}'::regclass AND a.grantee NOT IN (0, c.relowner)
  LOOP
    EXECUTE format('REVOKE UPDATE, DELETE, TRUNCATE ON {TABLE} FROM %s', grantee);
  END LOOP;
END $$
""".strip(),
    "CREATE FUNCTION refuse_retention_record_change() RETURNS trigger LANGUAGE plpgsql AS $$"
    " BEGIN RAISE EXCEPTION 'retention records are never changed or removed'; END $$",
    # The owner and superusers are not bound by grants.
    f"CREATE TRIGGER retention_records_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON {TABLE}"
    " FOR EACH STATEMENT EXECUTE FUNCTION refuse_retention_record_change()",
)

DOWNGRADE = (
    f"DROP TRIGGER retention_records_append_only ON {TABLE}",
    "DROP FUNCTION refuse_retention_record_change()",
)
