"""
Build the GraphQL createCommitOnBranch request for the release sync PR.

Prints JSON for `gh api graphql --input -`. The commit:
  - sets the version in develop's own copies of every version file
    (bump_version.py: services/backend/pyproject.toml, clients/web/package.json
    and package-lock.json), changing only those lines; develop may have
    changed the rest since the release was cut
  - replaces CHANGELOG.md with the one semantic-release regenerated

Commits made through this API with the workflow token are signed by GitHub,
which develop's signed-commit ruleset requires. Called by the `release` job
in .github/workflows/ci-server.yml; runnable locally (no network).
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bump_version import (  # noqa: E402  (sibling script, not a package)
    PACKAGE_JSON,
    PACKAGE_LOCK,
    PYPROJECT,
    set_package_json_version,
    set_package_lock_version,
    set_pyproject_version,
)

MUTATION = """
mutation ($input: CreateCommitOnBranchInput!) {
  createCommitOnBranch(input: $input) {
    commit { url }
  }
}
"""


def encode(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, help="owner/name")
    parser.add_argument("--branch", required=True, help="sync branch name")
    parser.add_argument("--head", required=True, help="expected head oid (develop sha)")
    parser.add_argument("--version", required=True)
    parser.add_argument(
        "--pyproject", required=True, type=Path, help="develop's pyproject.toml"
    )
    parser.add_argument(
        "--package-json", required=True, type=Path, help="develop's package.json"
    )
    parser.add_argument(
        "--package-lock", required=True, type=Path, help="develop's package-lock.json"
    )
    parser.add_argument("--changelog", required=True, type=Path)
    args = parser.parse_args()

    files = {
        PYPROJECT: set_pyproject_version(
            args.pyproject.read_text(encoding="utf-8"), args.version
        ),
        PACKAGE_JSON: set_package_json_version(
            args.package_json.read_text(encoding="utf-8"), args.version
        ),
        PACKAGE_LOCK: set_package_lock_version(
            args.package_lock.read_text(encoding="utf-8"), args.version
        ),
        "CHANGELOG.md": args.changelog.read_text(encoding="utf-8"),
    }

    payload = {
        "query": MUTATION,
        "variables": {
            "input": {
                "branch": {
                    "repositoryNameWithOwner": args.repo,
                    "branchName": args.branch,
                },
                "message": {
                    "headline": f"chore(release): sync v{args.version} to develop"
                },
                "expectedHeadOid": args.head,
                "fileChanges": {
                    "additions": [
                        {"path": path, "contents": encode(text)}
                        for path, text in files.items()
                    ]
                },
            }
        },
    }

    json.dump(payload, sys.stdout)


if __name__ == "__main__":
    main()
