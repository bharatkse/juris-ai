#!/usr/bin/env bash
# Create the two database roles of the gateway's audit, or bring their
# passwords in line. Roles belong to the whole Postgres server; what they may
# do is granted per database by the migration. Safe to run again.
#
#   POSTGRES_CONTAINER   default juris_ai_postgres
#   DB_USER              the database's owner
#   DB_NAME              the database that holds the audit tables
#   WRITER_PASSWORD, OPERATOR_PASSWORD   letters, digits, - and _ only
set -euo pipefail

POSTGRES_CONTAINER="${POSTGRES_CONTAINER:-juris_ai_postgres}"
: "${DB_USER:?}" "${DB_NAME:?}" "${WRITER_PASSWORD:?}" "${OPERATOR_PASSWORD:?}"

for password in "$WRITER_PASSWORD" "$OPERATOR_PASSWORD"; do
    if [[ ! "$password" =~ ^[A-Za-z0-9_-]{16,}$ ]]; then
        echo "error: a role password needs 16 or more letters, digits, - or _." >&2
        exit 1
    fi
done

role_sql() {
    cat <<SQL
DO \$\$ BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '$1') THEN
        CREATE ROLE $1;
    END IF;
END \$\$;
ALTER ROLE $1 WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD '$2';
GRANT CONNECT ON DATABASE "$DB_NAME" TO $1;
SQL
}

# On stdin, so that no password shows in a process list.
{
    role_sql mcp_gateway_writer "$WRITER_PASSWORD"
    role_sql mcp_gateway_operator "$OPERATOR_PASSWORD"
} | docker exec -i "$POSTGRES_CONTAINER" \
    psql -q -v ON_ERROR_STOP=1 --username "$DB_USER" --dbname "$DB_NAME" >/dev/null

echo "The roles mcp_gateway_writer and mcp_gateway_operator are ready on $DB_NAME."
