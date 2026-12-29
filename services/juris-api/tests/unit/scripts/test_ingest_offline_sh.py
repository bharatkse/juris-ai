"""
Unit tests: scripts/bash/ingest_offline.sh resolves its input path.

The corpus (sample_data/) is at the repository root, not in services/juris-api,
so the default and any relative path resolve against the repository root,
from whatever directory the script is started in. The script runs from a
copy inside a throwaway repository layout (so the real corpus doesn't need
to be present), with a stub `poetry` on PATH that records the command
instead of running the ingestion.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "bash" / "ingest_offline.sh"


def _repo(tmp_path: Path) -> Path:
    """A minimal repository layout: services/juris-api/scripts/bash/ + sample_data/acts/."""

    repo = tmp_path / "repo"
    bash_dir = repo / "services" / "juris-api" / "scripts" / "bash"
    bash_dir.mkdir(parents=True)
    shutil.copy2(SCRIPT, bash_dir / SCRIPT.name)
    (repo / "sample_data" / "acts").mkdir(parents=True)
    return repo


def _run(tmp_path: Path, repo: Path, answer: str) -> subprocess.CompletedProcess[str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "poetry"
    stub.write_text('#!/usr/bin/env bash\necho "poetry $*"\n')
    stub.chmod(0o755)
    elsewhere = tmp_path / "elsewhere"  # deliberately not services/juris-api
    elsewhere.mkdir()
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
    return subprocess.run(
        ["bash", str(repo / "services" / "juris-api" / "scripts" / "bash" / SCRIPT.name)],
        input=f"{answer}\n",
        capture_output=True,
        text=True,
        cwd=elsewhere,
        env=env,
        check=False,
    )


def test_the_default_input_is_sample_data_at_the_repository_root(tmp_path: Path) -> None:
    repo = _repo(tmp_path)

    result = _run(tmp_path, repo, "")

    assert result.returncode == 0, result.stderr
    assert f"Input path   : {repo / 'sample_data'}" in result.stdout
    # The ingestion module is called with the resolved directory.
    assert result.stdout.split("poetry run python -m ")[1].split()[1] == str(repo / "sample_data")


def test_a_relative_input_resolves_against_the_repository_root(tmp_path: Path) -> None:
    repo = _repo(tmp_path)

    result = _run(tmp_path, repo, "sample_data/acts")

    assert result.returncode == 0, result.stderr
    assert f"Input path   : {repo / 'sample_data' / 'acts'}" in result.stdout


def test_a_missing_directory_is_refused(tmp_path: Path) -> None:
    repo = _repo(tmp_path)

    result = _run(tmp_path, repo, "no/such/dir")

    assert result.returncode == 1
    assert f"directory does not exist: {repo / 'no' / 'such' / 'dir'}" in result.stderr
