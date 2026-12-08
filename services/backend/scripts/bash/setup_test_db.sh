#!/usr/bin/env bash
# Create (if missing) the disposable test database the e2e, smoke and
# integration tests use, next to the dev database in the same local
# Postgres container, and give the restricted app role the same grants
# it has on the dev database. Idempotent; `make test-db` runs it and then
# applies the migrations to it.
#
# The tests never use the dev database: they write and clean up rows, and
# on 2026-12-07 a test cleanup deleted the dev compliance_log
# (docs/debug/2026-12-07-compliance-log-data-loss.md). tests/db_guard.py
# refuses to run them against a database whose name doesn't match
# TEST_DATABASE_PATTERN (default .+_test).
#
#   TEST_DB_NAME   the test database (default: <DB_NAME from .env>_test)
#
# Prints the test database's name on its last line.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
POSTGRES_CONTAINER="${POSTGRES_CONTAINER:-juris_ai_postgres}"

source "$REPO_ROOT/../../docker/dependencies/init/postgres/_create_app_role.lib"

if [[ ! -f "$REPO_ROOT/.env" ]]; then
    echo "error: $REPO_ROOT/.env not found." >&2
    exit 1
fi

# Only the keys needed, as in setup_app_role.sh (.env isn't valid bash).
for key in DB_USER DB_NAME APP_DB_USER APP_DB_PASSWORD; do
    line="$(grep -E "^${key}=" "$REPO_ROOT/.env" | tail -n1)"
    if [[ -n "$line" ]]; then
        export "${line?}"
    fi
done

: "${DB_USER:?DB_USER must be set in .env}"
: "${DB_NAME:?DB_NAME must be set in .env}"
: "${APP_DB_USER:?APP_DB_USER must be set in .env}"
: "${APP_DB_PASSWORD:?APP_DB_PASSWORD must be set in .env}"

TEST_DB_NAME="${TEST_DB_NAME:-${DB_NAME}_test}"

if [[ "$TEST_DB_NAME" == "$DB_NAME" || ! "$TEST_DB_NAME" =~ ^[a-z0-9_]+_test$ ]]; then
    echo "error: refusing test database name '$TEST_DB_NAME': it must end in _test and differ from the dev database '$DB_NAME'." >&2
    exit 1
fi

if ! docker inspect "$POSTGRES_CONTAINER" >/dev/null 2>&1; then
    echo "error: container '$POSTGRES_CONTAINER' not found. Start it first: ./setup.sh --install --dependency postgres" >&2
    exit 1
fi

exists="$(docker exec "$POSTGRES_CONTAINER" psql -U "$DB_USER" -d postgres -tAc \
    "SELECT 1 FROM pg_database WHERE datname = '$TEST_DB_NAME'")"
if [[ "$exists" != "1" ]]; then
    echo "Creating test database '$TEST_DB_NAME' (owner $DB_USER)..." >&2
    docker exec "$POSTGRES_CONTAINER" createdb -U "$DB_USER" -O "$DB_USER" "$TEST_DB_NAME"
fi

# The app role's grants and default privileges on the test database (the
# same SQL as the dev database's), before the migrations create tables.
ADMIN_ROLE="$DB_USER"
DB_NAME="$TEST_DB_NAME"
export ADMIN_ROLE DB_NAME APP_DB_USER APP_DB_PASSWORD
create_app_role_sql | docker exec -i "$POSTGRES_CONTAINER" \
    psql -q -v ON_ERROR_STOP=1 --username "$DB_USER" --dbname "$TEST_DB_NAME" >/dev/null

echo "$TEST_DB_NAME"
