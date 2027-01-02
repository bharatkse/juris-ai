"""
Tests for .claude/hooks/check-types-and-tests-on-stop.sh: when it skips the
type checks and unit tests, and that it runs them whenever it can't tell. Each
test uses a throwaway git repository and a stand-in for make.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

HOOK = (
    Path(__file__).resolve().parents[1]
    / ".claude/hooks/check-types-and-tests-on-stop.sh"
)
DOCS = re.findall(r"^  (\S+\.md)$", HOOK.read_text(), re.MULTILINE)

API = "services/juris-api"
PROMPTS = f"{API}/src/agentic/agents/prompts/templates"
MUST_RUN = [
    f"{PROMPTS}/legal.md",
    f"{PROMPTS}/contract.md",
    f"{API}/src/agentic/planning/prompts/templates/planning.md",
    "packages/authz/src/juris_authz/policy.yaml",
    "services/mcp-gateway/src/mcp_gateway/servers.yaml",
    f"{API}/src/adapters/persistence/sqlalchemy/migrations/versions/0001_x.py",
    f"{API}/src/adapters/persistence/sqlalchemy/migrations/env.py",
    f"{API}/poetry.lock",
    "packages/rag/poetry.lock",
    "Makefile",
    ".github/workflows/ci.yml",
    f"{API}/src/main.py",
    # Documentation by its name or place, but not on the list.
    "docs/guides/new-guide.md",
    f"{API}/src/agentic/tools/README.md",
    ".cursor/rules/testing.mdc",
    ".claude/rules/database-tests.md",
]


class Repo:
    def __init__(self, root: Path) -> None:
        self.root, self.calls, self.bin = root / "repo", root / "calls", root / "bin"
        self.bin.mkdir()
        self.program(
            "make",
            f'echo "$1" >> "{self.calls}"\n[ -z "$ON_MAKE" ] || eval "$ON_MAKE"\n',
        )
        self.root.mkdir()
        self.git("init", "-q")
        for path in [*DOCS, *MUST_RUN]:
            self.write(path, "original\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "start")

    def program(self, name: str, body: str) -> None:
        path = self.bin / name
        path.write_text("#!/bin/bash\n" + body)
        path.chmod(0o755)

    def git(self, *args: str) -> None:
        who = [
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.com",
            "-c",
            "commit.gpgsign=false",
        ]
        subprocess.run(
            ["git", *who, *args], cwd=self.root, check=True, capture_output=True
        )

    def write(self, path: str, text: str) -> None:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def stop(self, **env: str) -> list[str]:
        """End a turn; returns the make targets the hook ran."""
        self.calls.write_text("")
        result = subprocess.run(
            ["bash", str(HOOK)],
            input=json.dumps({"stop_hook_active": False}),
            env={
                **os.environ,
                "PATH": f"{self.bin}:{os.environ['PATH']}",
                "CLAUDE_PROJECT_DIR": str(self.root),
                **env,
            },
            capture_output=True,
            text=True,
            check=True,
        )
        self.output = result.stdout
        return self.calls.read_text().split()


BOTH = ["type-check", "test-unit"]


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    made = Repo(tmp_path)
    assert made.stop() == BOTH
    assert made.stop() == []
    return made


def test_the_list_names_only_documents_that_no_check_needs() -> None:
    assert len(DOCS) > 20
    assert not set(DOCS) & set(MUST_RUN)
    assert not [path for path in DOCS if "prompts" in path or "*" in path]


@pytest.mark.parametrize("path", MUST_RUN)
def test_a_change_outside_the_list_runs_the_checks(repo: Repo, path: str) -> None:
    repo.write(path, "changed\n")
    assert repo.stop() == BOTH


def test_changes_to_listed_documents_alone_are_skipped(repo: Repo) -> None:
    for path in DOCS:
        repo.write(path, "changed\n")
    assert repo.stop() == []


def test_a_listed_document_with_a_prompt_runs_the_checks(repo: Repo) -> None:
    repo.write("README.md", "changed\n")
    repo.write(f"{PROMPTS}/legal.md", "changed\n")
    assert repo.stop() == BOTH


@pytest.mark.parametrize("path", ["new.py", "docs/new.md", "new.lock"])
def test_a_new_file_runs_the_checks(repo: Repo, path: str) -> None:
    repo.write(path, "new\n")
    assert repo.stop() == BOTH


def test_a_deleted_file_runs_the_checks(repo: Repo) -> None:
    (repo.root / "Makefile").unlink()
    assert repo.stop() == BOTH


def test_code_moved_onto_a_listed_path_runs_the_checks(repo: Repo) -> None:
    shutil.move(repo.root / f"{API}/src/main.py", repo.root / "README.md")
    assert repo.stop() == BOTH


def test_a_folder_in_place_of_a_listed_document_is_not_left_out(repo: Repo) -> None:
    (repo.root / "README.md").unlink()
    repo.write("README.md/code.py", "new\n")
    assert repo.stop() == BOTH


@pytest.mark.parametrize("command", ["rev-parse --verify", "diff", "ls-files"])
def test_when_git_fails_the_checks_run_every_time(repo: Repo, command: str) -> None:
    real = shutil.which("git")
    repo.program("git", f'case "$*" in "{command}"*) exit 1;; esac\nexec {real} "$@"\n')
    assert repo.stop() == BOTH
    assert repo.stop() == BOTH


def test_an_unreadable_new_file_runs_the_checks_every_time(repo: Repo) -> None:
    (repo.root / "dangling").symlink_to("nowhere")
    assert repo.stop() == BOTH
    assert repo.stop() == BOTH


def test_a_change_during_the_run_runs_the_checks_again(repo: Repo) -> None:
    repo.write("Makefile", "changed\n")
    assert repo.stop(ON_MAKE="echo later > Makefile") == BOTH
    assert repo.stop() == BOTH
    assert repo.stop() == []


def test_a_failed_run_is_not_remembered_as_green(repo: Repo) -> None:
    repo.write("Makefile", "changed\n")
    assert repo.stop(ON_MAKE="exit 1") == BOTH
    assert json.loads(repo.output)["decision"] == "block"
    assert repo.stop() == BOTH
