#!/usr/bin/env bash
# Patch gate: a PATCH release (X.Y.Z, Z > 0) ships fixes only. Dependency,
# database-migration and Docker base-image changes must ship in a new MINOR.
#
# Usage: patch-gate.sh <version> <head-ref> [<base-ref>]
#   version   the version being released (X.Y.Z, a leading v is accepted)
#   head-ref  the commit being released (the develop commit promoted)
#   base-ref  what to diff against; default: the previous release of the
#             same X.Y line (highest vX.Y.N tag, rc tags excluded, N < Z)
#
# Skips (exit 0) when the version isn't a plain X.Y.Z or Z == 0 (a MINOR or
# MAJOR release may change anything). Exit 1 lists the offending files.
# Exit 2: usage error or the base can't be found.
#
# Gated paths:
#   - lock / requirements files: poetry.lock, uv.lock, requirements*.txt,
#     package-lock.json (its root "version" fields, which every release
#     bumps, are ignored)
#   - Alembic revisions: .../migrations/versions/
#   - Docker base images: a FROM line, or an ARG *_IMAGE default, changed in
#     any Dockerfile
#
# Called by cut-release.sh and the promote job (ci-server.yml); runnable
# locally with full history and tags.
set -euo pipefail

version=${1:?version (X.Y.Z)}
head=${2:?head ref}
base=${3:-}

version=${version#v}

if [[ ! "$version" =~ ^([0-9]+)\.([0-9]+)\.([0-9]+)$ ]]; then
  echo "Patch gate: ${version} isn't a plain X.Y.Z release; skipped."
  exit 0
fi
major=${BASH_REMATCH[1]}
minor=${BASH_REMATCH[2]}
patch=${BASH_REMATCH[3]}

if ((patch == 0)); then
  echo "Patch gate: ${version} is a MINOR/MAJOR release; skipped."
  exit 0
fi

if [[ -z "$base" ]]; then
  base=$(git tag --list "v${major}.${minor}.*" |
    sed -n "s/^v${major}\.${minor}\.\([0-9][0-9]*\)$/\1/p" |
    awk -v z="$patch" '$1 < z' | sort -n | tail -1)
  if [[ -z "$base" ]]; then
    echo "::error::Patch gate: no earlier v${major}.${minor}.* release to compare ${version} with." >&2
    exit 2
  fi
  base="v${major}.${minor}.${base}"
fi

for ref in "$base" "$head"; do
  if ! git rev-parse -q --verify "${ref}^{commit}" > /dev/null; then
    echo "::error::Patch gate: unknown ref ${ref}." >&2
    exit 2
  fi
done

offending=()

while IFS= read -r path; do
  case "$path" in
    */migrations/versions/*)
      offending+=("${path}  (database migration)")
      ;;
    poetry.lock | */poetry.lock | uv.lock | */uv.lock | requirements*.txt | */requirements*.txt)
      offending+=("${path}  (dependencies)")
      ;;
    package-lock.json | */package-lock.json)
      # Every release bumps the root package's own version here; only a
      # change beyond those two fields is a dependency change.
      if ! python3 - "$base" "$head" "$path" << 'EOF'; then
import json, subprocess, sys

base, head, path = sys.argv[1:]

def load(ref):
    try:
        blob = subprocess.run(["git", "show", f"{ref}:{path}"], check=True,
                              capture_output=True, text=True).stdout
    except subprocess.CalledProcessError:
        return None  # added or deleted: a dependency change
    data = json.loads(blob)
    data.pop("version", None)
    data.get("packages", {}).get("", {}).pop("version", None)
    return data

sys.exit(0 if load(base) == load(head) else 1)
EOF
        offending+=("${path}  (dependencies)")
      fi
      ;;
    Dockerfile | */Dockerfile | *.Dockerfile | */Dockerfile.*)
      if grep -Eq '^[-+][[:space:]]*(FROM[[:space:]]|ARG[[:space:]]+[A-Za-z0-9_]*IMAGE[A-Za-z0-9_]*=)' \
        <<< "$(git diff --unified=0 "$base" "$head" -- "$path")"; then
        offending+=("${path}  (Docker base image)")
      fi
      ;;
  esac
done < <(git diff --name-only "$base" "$head")

if ((${#offending[@]} == 0)); then
  echo "Patch gate: ${version} (${base}..${head}) changes no dependencies, migrations or base images."
  exit 0
fi

# The annotation is one line (GitHub shows only the first), so it names the
# files itself; the list below repeats them one per line for the log.
shown=10
files=$(printf '%s\n' "${offending[@]:0:shown}" | sed 's/  (.*//' | paste -sd, - | sed 's/,/, /g')
if ((${#offending[@]} > shown)); then
  files+=", and $((${#offending[@]} - shown)) more"
fi
{
  echo "::error::Patch gate: ${version} is a PATCH release, but ${base}..${head} changes files that must ship in a new MINOR (${files}). Re-run Cut Release with force_minor: true."
  printf '  %s\n' "${offending[@]}"
} >&2
exit 1
