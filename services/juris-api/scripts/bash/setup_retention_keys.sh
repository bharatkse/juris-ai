#!/usr/bin/env bash
# The API's two retention keys as files: one for the hashes in the compliance
# log, one for the chained record of purges. Safe to run again: a key that
# exists is never replaced.
#
#   SECRETS_DIR   default docker/server/secrets
#   PYTHON        default the repo's .venv
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)"
SECRETS_DIR="${SECRETS_DIR:-$REPO_ROOT/docker/server/secrets}"
PYTHON="${PYTHON:-$REPO_ROOT/.venv/bin/python}"

mkdir -p "$SECRETS_DIR"
umask 077

create() {
    local file="$SECRETS_DIR/$1"
    if [[ -s "$file" ]]; then
        echo "kept     $file"
        return
    fi
    PYTHONPATH="$REPO_ROOT/packages/crypto/src" "$PYTHON" -m juris_crypto "$2" >"$file.new"
    mv "$file.new" "$file"
    echo "created  $file"
}

today="$(date +%Y%m%d)"
create compliance_hash_keys "hash-$today"
create purge_chain_keys "purge-$today"

echo
echo "Restart the API to load them. Back up $SECRETS_DIR now, apart from the"
echo "database: lost keys can't be replaced."
