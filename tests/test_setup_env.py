"""
setup.sh's environment step (prepare_env), run in a temporary copy: it writes
services/juris-api/.env from env.example, and a missing GROQ_API_KEY is a
warning, never a failure. No Docker command runs.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    backend = tmp_path / "services" / "juris-api"
    backend.mkdir(parents=True)
    shutil.copy(
        REPO / "services" / "juris-api" / "env.example", backend / "env.example"
    )
    source = (REPO / "setup.sh").read_text()
    assert source.rstrip().endswith('main "$@"')
    # Only the function under test, in place of the whole run.
    call = 'NON_INTERACTIVE="$1"\nprepare_env\n'
    (tmp_path / "setup.sh").write_text(source.rstrip().removesuffix('main "$@"') + call)
    return tmp_path


def _run(
    checkout: Path, *, non_interactive: bool, typed: str = "", key: str | None = None
) -> tuple[subprocess.CompletedProcess[str], str]:
    env = {name: value for name, value in os.environ.items() if name != "GROQ_API_KEY"}
    if key is not None:
        env["GROQ_API_KEY"] = key
    done = subprocess.run(
        ["bash", str(checkout / "setup.sh"), "true" if non_interactive else "false"],
        input=typed,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    lines = (checkout / "services" / "juris-api" / ".env").read_text().splitlines()
    [saved] = [line for line in lines if line.startswith("GROQ_API_KEY=")]
    return done, saved.partition("=")[2]


@pytest.mark.parametrize(
    ("non_interactive", "typed"), [(True, ""), (False, "\n"), (False, "")]
)
def test_no_groq_key_is_a_warning_and_the_placeholder_is_cleared(
    checkout: Path, non_interactive: bool, typed: str
) -> None:
    done, saved = _run(checkout, non_interactive=non_interactive, typed=typed)
    assert done.returncode == 0, done.stderr
    assert saved == ""
    assert "WARNING: no GROQ_API_KEY" in done.stderr


def test_a_skipped_key_is_not_asked_for_again(checkout: Path) -> None:
    _run(checkout, non_interactive=False, typed="\n")
    done, saved = _run(checkout, non_interactive=False, typed="typed-later\n")
    assert (done.returncode, saved) == (0, "")
    assert "press Enter" not in done.stdout


@pytest.mark.parametrize("how", ["typed", "environment"])
def test_a_given_key_is_saved_without_a_warning(checkout: Path, how: str) -> None:
    if how == "typed":
        done, saved = _run(checkout, non_interactive=False, typed="test-key\n")
    else:
        done, saved = _run(checkout, non_interactive=True, key="test-key")
    assert (done.returncode, saved) == (0, "test-key")
    assert "WARNING" not in done.stderr
