"""
Tests for .github/scripts/e2e_gate.py: which pull requests skip e2e, and which
results let one merge.
"""

from __future__ import annotations

import itertools
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github/scripts/e2e_gate.py"
sys.path.insert(0, str(SCRIPT.parent))

from e2e_gate import SAFE_FOLDERS, problem  # noqa: E402

PROMPT = "services/juris-api/src/agentic/agents/prompts/templates/legal.md"


def _git(repo: Path, *args: str) -> None:
    who = [
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@example.com",
        "-c",
        "commit.gpgsign=false",
    ]
    subprocess.run(["git", *who, *args], cwd=repo, check=True, capture_output=True)


def _write(repo: Path, path: str, text: str) -> None:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)


def _changes(repo: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "changes"],
        cwd=repo,
        capture_output=True,
        text=True,
    )


def _pull_request(
    repo: Path, changed: list[str], *, moved: tuple[str, str] | None = None
) -> str:
    """The answer for a merge commit like the one GitHub checks out."""

    repo.mkdir()
    _git(repo, "init", "-q", "-b", "develop")
    for path in {*changed, "services/juris-api/src/old.py"}:
        _write(repo, path, "original\n" * 20)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "start")
    _git(repo, "switch", "-q", "-c", "feature")
    for path in changed:
        _write(repo, path, "changed\n")
    if moved:
        (repo / moved[1]).parent.mkdir(parents=True, exist_ok=True)
        _git(repo, "mv", *moved)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "change")
    # develop moves on: its own changes are not the pull request's.
    _git(repo, "switch", "-q", "develop")
    _write(repo, "packages/rag/other.py", "new on develop\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "develop moves on")
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge", "feature")
    result = _changes(repo)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


@pytest.mark.parametrize(
    "changed",
    [
        [
            "docs/README.md",
            "services/juris-api/docs/api.md",
            "docs/images/readme/home.png",
        ],
        [".claude/hooks/block-rm.py", ".claude/settings.json"],
        ["clients/web/src/app/page.tsx", "clients/web/package-lock.json"],
        ["clients/web/openapi/openapi.json", "clients/web/src/types/openapi.d.ts"],
    ],
)
def test_changes_in_safe_folders_alone_skip_e2e(
    tmp_path: Path, changed: list[str]
) -> None:
    assert _pull_request(tmp_path / "repo", changed) == "e2e=false"


@pytest.mark.parametrize(
    "path",
    [
        PROMPT,
        "services/juris-api/src/agentic/planning/prompts/templates/planning.md",
        "services/juris-api/src/main.py",
        "services/juris-api/src/agentic/README.md",
        "services/juris-api/poetry.lock",
        "services/mcp-gateway/src/mcp_gateway/servers.yaml",
        "packages/authz/src/juris_authz/policy.yaml",
        ".github/workflows/integration-tests.yaml",
        ".github/scripts/e2e_gate.py",
        "docker/server/Dockerfile",
        "Makefile",
        "README.md",
        # Look like a safe folder, but aren't.
        "docsx/a.md",
        "clients.py",
        "services/docs/a.md",
        ".claude",
    ],
)
def test_any_other_file_runs_e2e_even_among_safe_ones(
    tmp_path: Path, path: str
) -> None:
    assert _pull_request(tmp_path / "repo", ["docs/README.md", path]) == "e2e=true"


def test_code_moved_into_a_safe_folder_runs_e2e(tmp_path: Path) -> None:
    moved = ("services/juris-api/src/old.py", "docs/old.py")
    assert (
        _pull_request(tmp_path / "repo", ["docs/README.md"], moved=moved) == "e2e=true"
    )


def test_an_empty_change_runs_e2e(tmp_path: Path) -> None:
    assert _pull_request(tmp_path / "repo", []) == "e2e=true"


def test_detection_fails_without_a_merge_commit_to_compare(tmp_path: Path) -> None:
    result = _changes(tmp_path)
    assert result.returncode != 0
    assert "e2e=" not in result.stdout


def test_the_prompts_are_in_no_safe_folder() -> None:
    prompts = [
        p.relative_to(ROOT).as_posix() for p in ROOT.glob("services/**/prompts/**/*.md")
    ]
    assert PROMPT in prompts
    assert not [path for path in prompts if path.startswith(SAFE_FOLDERS)]


RESULTS = ["success", "failure", "cancelled", "skipped", ""]


def test_only_two_combinations_let_a_pull_request_merge() -> None:
    passing = [
        (detection, e2e, tests)
        for detection, e2e, tests in itertools.product(
            RESULTS, ["true", "false", ""], RESULTS
        )
        if problem(detection=detection, e2e=e2e, tests=tests) is None
    ]
    assert passing == [("success", "true", "success"), ("success", "false", "skipped")]


@pytest.mark.parametrize(
    ("e2e", "tests", "code"),
    [
        ("true", "success", 0),
        ("false", "skipped", 0),
        ("true", "skipped", 1),
        ("true", "failure", 1),
    ],
)
def test_the_verdict_is_the_exit_code(e2e: str, tests: str, code: int) -> None:
    env = {
        **os.environ,
        "DETECTION_RESULT": "success",
        "E2E_NEEDED": e2e,
        "TESTS_RESULT": tests,
    }
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "verdict"], env=env, capture_output=True
    )
    assert result.returncode == code


def test_a_verdict_without_the_results_fails() -> None:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"DETECTION_RESULT", "E2E_NEEDED"}
    }
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "verdict"], env=env, capture_output=True
    )
    assert result.returncode != 0
