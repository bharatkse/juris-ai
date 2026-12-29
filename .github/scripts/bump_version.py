#!/usr/bin/env python3
"""
Set or check the app version in every file that carries it.

The source of truth is [project].version in services/juris-api/pyproject.toml
(the file python-semantic-release versions). These copies must agree with it:

  clients/web/package.json            top-level "version"
  clients/web/package-lock.json       top-level "version" and packages[""].version

Not synced, on purpose:
  - packages/rag (juris-rag) keeps its own version. It's a library the backend
    takes as a path dependency, and services/juris-api/poetry.lock records its
    version: bumping it means `poetry lock`, which neither semantic-release nor
    the release sync PR can run.
  - The backend reads its version at runtime (config/version.py), and the
    image gets the exact build version as APP_VERSION (docker/server/Dockerfile).

Usage:
  bump_version.py X.Y.Z [--dry-run]     write X.Y.Z into every file
  bump_version.py --check [--expect V]  fail unless every file agrees (and, with
                                        --expect, equals V)

The release sync PR (sync_release_payload.py) uses the same set_* functions on
develop's copies, so a release and a manual bump edit the same lines. Edits are
line-targeted (no JSON re-serialization), so formatting and key order survive.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

PYPROJECT = "services/juris-api/pyproject.toml"
PACKAGE_JSON = "clients/web/package.json"
PACKAGE_LOCK = "clients/web/package-lock.json"

SEMVER = re.compile(r"^\d+\.\d+\.\d+$")

# [project].version is the first top-level `version = "..."` line; the
# inline-table dependency versions are never at the start of a line.
PYPROJECT_VERSION_LINE = re.compile(r'^version = "[^"]*"$', re.MULTILINE)

# npm writes 2-space JSON: a top-level key sits at exactly two spaces.
TOP_LEVEL_VERSION_LINE = re.compile(r'^  "version": "[^"]*",?$', re.MULTILINE)

# The root package's entry in a v2/v3 lockfile: `"": {` under "packages",
# whose own keys sit at six spaces.
ROOT_PACKAGE_VERSION_LINE = re.compile(
    r'(^    "": \{\n(?:      .*\n)*?)(      "version": "[^"]*")', re.MULTILINE
)


def _replace_line(match: re.Match[str], version: str) -> str:
    line = match.group(0)
    comma = "," if line.endswith(",") else ""
    return f'  "version": "{version}"{comma}'


def set_pyproject_version(text: str, version: str) -> str:
    updated, count = PYPROJECT_VERSION_LINE.subn(
        f'version = "{version}"', text, count=1
    )
    if count != 1:
        raise SystemExit("no top-level `version = ...` line in pyproject.toml")

    actual = tomllib.loads(updated)["project"]["version"]
    if actual != version:
        raise SystemExit(f"set project.version to {actual!r}, expected {version!r}")
    return updated


def set_package_json_version(text: str, version: str) -> str:
    updated, count = TOP_LEVEL_VERSION_LINE.subn(
        lambda m: _replace_line(m, version), text, count=1
    )
    if count != 1:
        raise SystemExit('no top-level "version" line in package.json')

    if json.loads(updated)["version"] != version:
        raise SystemExit("package.json: top-level version didn't change as expected")
    return updated


def set_package_lock_version(text: str, version: str) -> str:
    updated = set_package_json_version(text, version)

    updated, count = ROOT_PACKAGE_VERSION_LINE.subn(
        lambda m: f'{m.group(1)}      "version": "{version}"', updated, count=1
    )
    if count != 1:
        raise SystemExit('no packages[""].version line in package-lock.json')

    data = json.loads(updated)
    if data["version"] != version or data["packages"][""]["version"] != version:
        raise SystemExit("package-lock.json: root versions didn't change as expected")
    return updated


SETTERS = {
    PYPROJECT: set_pyproject_version,
    PACKAGE_JSON: set_package_json_version,
    PACKAGE_LOCK: set_package_lock_version,
}


def read_versions(root: Path) -> dict[str, str]:
    """Every synced location and the version it holds now."""
    pyproject = tomllib.loads((root / PYPROJECT).read_text(encoding="utf-8"))
    package = json.loads((root / PACKAGE_JSON).read_text(encoding="utf-8"))
    lock = json.loads((root / PACKAGE_LOCK).read_text(encoding="utf-8"))

    return {
        f"{PYPROJECT} [project].version": pyproject["project"]["version"],
        f"{PACKAGE_JSON} version": package["version"],
        f"{PACKAGE_LOCK} version": lock["version"],
        f'{PACKAGE_LOCK} packages[""].version': lock["packages"][""]["version"],
    }


def check(root: Path, expect: str | None) -> int:
    versions = read_versions(root)
    source = versions[f"{PYPROJECT} [project].version"]
    wanted = expect or source

    wrong = {where: v for where, v in versions.items() if v != wanted}
    for where, v in versions.items():
        print(f"{'ok ' if v == wanted else 'BAD'} {v:<12} {where}")

    if wrong:
        if expect:
            print(f"::error::Expected every version file at {expect}.", file=sys.stderr)
        else:
            print(
                f"::error::Version files disagree with {PYPROJECT} ({source}). "
                f"Fix with: python3 .github/scripts/bump_version.py {source}",
                file=sys.stderr,
            )
        return 1
    return 0


def bump(root: Path, version: str, dry_run: bool) -> int:
    for path, setter in SETTERS.items():
        file = root / path
        before = file.read_text(encoding="utf-8")
        after = setter(before, version)
        state = "unchanged" if after == before else "updated"
        print(f"{'would be ' if dry_run and after != before else ''}{state}: {path}")
        if not dry_run and after != before:
            file.write_text(after, encoding="utf-8")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("version", nargs="?", help="X.Y.Z to write")
    parser.add_argument("--dry-run", action="store_true", help="show, don't write")
    parser.add_argument("--check", action="store_true", help="verify the files agree")
    parser.add_argument("--expect", help="with --check: the version they must all hold")
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if args.check:
        if args.version:
            parser.error("--check takes no positional version (use --expect)")
        if args.expect and not SEMVER.match(args.expect):
            parser.error(f"--expect needs X.Y.Z, got {args.expect!r}")
        return check(args.root, args.expect)

    if not args.version:
        parser.error("give a version (X.Y.Z) or --check")
    version = args.version.removeprefix("v")
    if not SEMVER.match(version):
        parser.error(f"version must be X.Y.Z, got {args.version!r}")
    return bump(args.root, version, args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
