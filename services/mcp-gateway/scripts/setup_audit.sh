#!/usr/bin/env bash
# Everything the gateway's audit needs before the first start: its secret
# files, its two database roles and its tables. Safe to run again: a secret
# that exists is never replaced, and the roles' passwords follow the files.
#
#   SECRETS_DIR          default docker/mcp-gateway/secrets
#   POSTGRES_CONTAINER   default juris_ai_postgres
#   DB_USER, DB_PASSWORD, DB_NAME   the database's owner, and which database;
#                        those not set are read from ENV_FILE
#   AUDIT_DB_NAME        another database than DB_NAME
#   DB_PORT              default 5432, on this machine
#   GATEWAY_DB_HOST      default postgres: its name from the gateway's container
#   PYTHON               default the repo's .venv
set -euo pipefail

GATEWAY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_ROOT="$(cd "$GATEWAY_DIR/../.." && pwd)"
SECRETS_DIR="${SECRETS_DIR:-$REPO_ROOT/docker/mcp-gateway/secrets}"
PYTHON="${PYTHON:-$REPO_ROOT/.venv/bin/python}"
export POSTGRES_CONTAINER="${POSTGRES_CONTAINER:-juris_ai_postgres}"
GATEWAY_DB_HOST="${GATEWAY_DB_HOST:-postgres}"
DB_PORT="${DB_PORT:-5432}"
if [[ -n "${ENV_FILE:-}" ]]; then
    # Only the keys needed (.env isn't valid bash).
    for key in DB_USER DB_PASSWORD DB_NAME; do
        line="$(grep -E "^${key}=" "$ENV_FILE" | tail -n1)"
        if [[ -z "${!key:-}" && -n "$line" ]]; then
            export "${line?}"
        fi
    done
fi
DB_NAME="${AUDIT_DB_NAME:-${DB_NAME:-}}"
: "${DB_USER:?}" "${DB_PASSWORD:?}" "${DB_NAME:?}"
export DB_USER DB_NAME DB_PASSWORD DB_PORT

mkdir -p "$SECRETS_DIR"
chmod 700 "$SECRETS_DIR"
umask 077

# create <file> <command...>: the command's output, unless the file is there.
create() {
    local file="$SECRETS_DIR/$1"
    shift
    if [[ -s "$file" ]]; then
        echo "kept     $file"
        return
    fi
    "$@" >"$file.new"
    mv "$file.new" "$file"
    echo "created  $file"
}

new_key() { PYTHONPATH="$REPO_ROOT/packages/crypto/src" "$PYTHON" -m juris_crypto "$1"; }
new_url() {
    printf 'postgresql+asyncpg://%s:%s@%s:5432/%s\n' \
        "$1" "$("$PYTHON" -c 'import secrets; print(secrets.token_urlsafe(32))')" \
        "$GATEWAY_DB_HOST" "$DB_NAME"
}
password_in() { sed -E 's#^[^:]+://[^:]+:([^@]+)@.*$#\1#' "$SECRETS_DIR/$1"; }

today="$(date +%Y%m%d)"
create audit_content_keys new_key "content-$today"
create audit_index_keys new_key "index-$today"
create audit_chain_keys new_key "chain-$today"
# For the users' Gmail connections; not used until Gmail is set up.
create connection_keys new_key "connection-$today"
create audit_database_url new_url mcp_gateway_writer
create audit_operator_database_url new_url mcp_gateway_operator

WRITER_PASSWORD="$(password_in audit_database_url)" \
OPERATOR_PASSWORD="$(password_in audit_operator_database_url)" \
    "$GATEWAY_DIR/scripts/setup_audit_roles.sh"

MCP_GATEWAY_AUDIT_ADMIN_DATABASE_URL="$("$PYTHON" -c '
import os
from urllib.parse import quote
e = os.environ
print("postgresql+asyncpg://%s:%s@127.0.0.1:%s/%s" % (
    quote(e["DB_USER"], safe=""), quote(e["DB_PASSWORD"], safe=""), e["DB_PORT"], e["DB_NAME"]))
')"
export MCP_GATEWAY_AUDIT_ADMIN_DATABASE_URL
cd "$GATEWAY_DIR"
PYTHONPATH=src "$PYTHON" -m alembic upgrade head
echo "The audit tables on $DB_NAME are up to date."
echo
echo "Back up $SECRETS_DIR now, apart from the database: lost keys can't be replaced."
