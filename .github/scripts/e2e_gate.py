"""
Whether a pull request needs the e2e tests, and whether their outcome lets it merge.

    e2e_gate.py changes   prints e2e=true or e2e=false for the checked-out merge commit
    e2e_gate.py verdict   exits 0 only if e2e passed, or was rightly skipped

Used by .github/workflows/integration-tests.yaml. Both fail closed: anything
unexpected runs the tests, or fails the check.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path

# The only folders whose changes can't affect the API. Not file types: the agents'
# prompts are Markdown too, and live under services/juris-api/src. The OpenAPI file
# and the generated types are in clients/: ci.yml's API Contract job checks them.
SAFE_FOLDERS = (
    ".claude/",
    "clients/",
    "docs/",
    "services/juris-api/docs/",
)


def changed_files(repo: Path) -> list[str]:
    """What the merge commit changes on the base branch; a moved file counts twice."""

    out = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", "-z", "HEAD^1", "HEAD"],
        cwd=repo,
        check=True,
        capture_output=True,
    ).stdout.decode("utf-8", errors="surrogateescape")
    return [path for path in out.split("\0") if path]


def files_that_need_e2e(paths: Iterable[str]) -> list[str]:
    return [path for path in paths if not path.startswith(SAFE_FOLDERS)]


def problem(*, detection: str, e2e: str, tests: str) -> str | None:
    """Why the pull request may not merge, from the results of the two jobs before."""

    if detection != "success":
        return f"Path detection ended as {detection!r}, so it isn't known if e2e was needed."
    if e2e == "true":
        return (
            None
            if tests == "success"
            else f"The e2e tests were needed and ended as {tests!r}."
        )
    if e2e == "false":
        return (
            None
            if tests == "skipped"
            else f"The e2e tests ended as {tests!r}, not skipped."
        )
    return f"Path detection gave no answer ({e2e!r})."


def main(command: str) -> int:
    if command == "changes":
        paths = changed_files(Path.cwd())
        needing = files_that_need_e2e(paths)
        # An empty change is not one that is known to be safe.
        needed = bool(needing) or not paths
        print(
            f"{len(paths)} files changed, {len(needing)} of them need e2e.",
            file=sys.stderr,
        )
        for path in needing[:10]:
            print(f"  {path!r}", file=sys.stderr)
        print(f"e2e={'true' if needed else 'false'}")
        return 0
    if command == "verdict":
        found = problem(
            detection=os.environ["DETECTION_RESULT"],
            e2e=os.environ["E2E_NEEDED"],
            tests=os.environ["TESTS_RESULT"],
        )
        print(
            f"::error::{found}"
            if found
            else "E2e passed, or wasn't needed for these files."
        )
        return 1 if found else 0
    print(f"Unknown command {command!r}.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) == 2 else ""))
