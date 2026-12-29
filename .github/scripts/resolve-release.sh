#!/usr/bin/env bash
# Work out what merging develop into main releases: the release candidate
# built for the develop commit being promoted, and the digest it was
# published under.
#
# Usage: resolve-release.sh <source-sha> [--force-minor | --release-version X.Y.Z]
#   source-sha = the develop commit being promoted (the release PR's head).
#   --force-minor         (Cut Release) release a pending PATCH as the next
#                         MINOR instead, e.g. when the patch gate refuses it.
#                         No effect when the release is already a minor or
#                         major.
#   --release-version V   (promotion) the version the release PR's branch
#                         names (release/cut-vV). Accepted when it is what
#                         this commit releases, or that release's forced
#                         minor; anything else fails.
#
# A forced minor is the last full release with its minor bumped and patch
# reset (0.2.1 -> 0.3.0), the same as `semantic-release version --minor`
# once rc tags are out of the way (the release job checks they agree). The
# image promoted is still the rc built for this commit (e.g. 0.2.2-rc.3 is
# released as 0.3.0): only the version differs.
#
# Prints KEY=VALUE lines (for $GITHUB_OUTPUT):
#   released=true|false
#   version=X.Y.Z          rc_tag=vX.Y.Z-rc.N          digest=sha256:...
#   forced_minor=true|false
# released=false (and nothing else) when there is nothing to release.
# Exits non-zero when a release IS pending but can't be promoted safely
# (no rc built for this commit, version mismatch, tag already exists).
#
# Must run inside the repo with full history and tags; needs
# python-semantic-release on PATH.
set -euo pipefail

source_sha=${1:?source sha}
mode=${2:-}
release_version=""
case "$mode" in
  "") ;;
  --force-minor) ;;
  --release-version)
    release_version=${3:?--release-version needs X.Y.Z}
    release_version=${release_version#v}
    ;;
  *)
    echo "unknown option: ${mode}" >&2
    exit 2
    ;;
esac
repo_root=$(git rev-parse --show-toplevel)

# Highest rc tag on exactly this commit (a re-run build can add a second).
rc_tag=$(git -C "$repo_root" tag --points-at "$source_sha" --list 'v*-rc.*' | sort -V | tail -1)

# What semantic-release would release from this commit on main.
git -C "$repo_root" checkout -q -B main "$source_sha"
next=$(cd "$repo_root/services/juris-api" && semantic-release version --print 2>/dev/null)
# The last full release REACHABLE from this commit. Not semantic-release's
# --print-last-released: that reports the newest version tag anywhere in
# the repo, rc tags on later commits included, which made "nothing new
# since the last release" look like "a release is pending but has no rc".
last_tag=$(git -C "$repo_root" describe --tags --abbrev=0 --match 'v[0-9]*' --exclude '*-rc.*' "$source_sha" 2> /dev/null || true)
last=${last_tag#v}

if [[ -z "$rc_tag" ]]; then
  if [[ "$next" == "$last" ]]; then
    echo "released=false"
    exit 0
  fi
  echo "A release (${next}) is pending, but ${source_sha} has no rc tag: its develop build hasn't published an image (still running, or failed). Wait for it, then re-run." >&2
  exit 1
fi

rc=${rc_tag#v}
version=${rc%-rc.*}

if [[ "$next" != "$version" ]]; then
  echo "rc ${rc_tag} implies ${version}, but semantic-release computes ${next} for ${source_sha}." >&2
  exit 1
fi

# A forced minor: only ever turns a pending PATCH into the next MINOR.
forced_minor=false
forced=""
if [[ "$last" =~ ^([0-9]+)\.([0-9]+)\.[0-9]+$ ]]; then
  forced="${BASH_REMATCH[1]}.$((BASH_REMATCH[2] + 1)).0"
fi
is_patch=false
if [[ -n "$forced" && "${version%.*}" == "${last%.*}" ]]; then
  is_patch=true
fi

case "$mode" in
  --force-minor)
    if [[ "$is_patch" == true ]]; then
      echo "force_minor: releasing ${forced} instead of the patch ${version} (${rc_tag})." >&2
      version=$forced
      forced_minor=true
    else
      echo "force_minor: ${version} is already a minor or major release; nothing to force." >&2
    fi
    ;;
  --release-version)
    if [[ "$release_version" == "$version" ]]; then
      :
    elif [[ "$is_patch" == true && "$release_version" == "$forced" ]]; then
      echo "Release branch names ${release_version}: the forced minor of ${version} (${rc_tag})." >&2
      version=$forced
      forced_minor=true
    else
      echo "The release branch names ${release_version}, but ${source_sha} releases ${version} (${rc_tag})${forced:+; its forced minor would be ${forced}}. Close the PR and cut the release again." >&2
      exit 1
    fi
    ;;
esac

if git -C "$repo_root" rev-parse -q --verify "refs/tags/v${version}" >/dev/null; then
  echo "v${version} already exists." >&2
  exit 1
fi

# The develop build records the digest it pushed in the annotated rc tag.
digest=$(git -C "$repo_root" tag --list --format='%(contents)' "$rc_tag" | sed -n 's/^digest: \(sha256:[0-9a-f]\{64\}\)$/\1/p')

if [[ -z "$digest" ]]; then
  echo "${rc_tag} doesn't record an image digest (expected a 'digest: sha256:...' line)." >&2
  exit 1
fi

echo "released=true"
echo "version=${version}"
echo "rc_tag=${rc_tag}"
echo "digest=${digest}"
echo "forced_minor=${forced_minor}"
