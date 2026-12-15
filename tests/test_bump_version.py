"""Tests for .github/scripts/bump_version.py (set / check the app version).

Run with: make test-root TARGET=tests/test_bump_version.py
"""

import importlib.util
import json
import shutil
import subprocess
import sys

import pytest
from gh_stub import REPO_ROOT

SCRIPT = REPO_ROOT / ".github" / "scripts" / "bump_version.py"

spec = importlib.util.spec_from_file_location("bump_version", SCRIPT)
bump_version = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bump_version)

FILES = [
    bump_version.PYPROJECT,
    bump_version.PACKAGE_JSON,
    bump_version.PACKAGE_LOCK,
]


@pytest.fixture
def root(tmp_path):
    """A copy of the repo's real version files."""
    for path in FILES:
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO_ROOT / path, tmp_path / path)
    return tmp_path


def run(*args, root):
    return subprocess.run(
        [sys.executable, SCRIPT, *args, "--root", root],
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_repo_version_files_agree():
    """The same check CI's Version Consistency job runs."""
    result = subprocess.run(
        [sys.executable, SCRIPT, "--check"], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_bump_changes_only_the_version_lines(root):
    before = {path: (root / path).read_text().splitlines() for path in FILES}

    result = run("9.8.7", root=root)

    assert result.returncode == 0, result.stderr
    # pyproject: one line; package.json: one; package-lock.json: two.
    expected_changes = {
        bump_version.PYPROJECT: ['version = "9.8.7"'],
        bump_version.PACKAGE_JSON: ['  "version": "9.8.7",'],
        bump_version.PACKAGE_LOCK: [
            '  "version": "9.8.7",',
            '      "version": "9.8.7",',
        ],
    }
    for path in FILES:
        after = (root / path).read_text().splitlines()
        changed = [
            new for old, new in zip(before[path], after, strict=True) if old != new
        ]
        assert changed == expected_changes[path], path
    assert run("--check", "--expect", "9.8.7", root=root).returncode == 0


def test_bump_leaves_dependency_versions_alone(root):
    lock_before = json.loads((root / bump_version.PACKAGE_LOCK).read_text())

    run("9.8.7", root=root)

    lock_after = json.loads((root / bump_version.PACKAGE_LOCK).read_text())
    for name, entry in lock_before["packages"].items():
        if name:
            assert lock_after["packages"][name] == entry, name


def test_dry_run_writes_nothing(root):
    before = {path: (root / path).read_bytes() for path in FILES}

    result = run("9.8.7", "--dry-run", root=root)

    assert result.returncode == 0
    assert "would be updated" in result.stdout
    assert {path: (root / path).read_bytes() for path in FILES} == before


def test_check_fails_on_a_stale_copy_and_says_how_to_fix(root):
    package = root / bump_version.PACKAGE_JSON
    data = json.loads(package.read_text())
    source = data["version"]
    package.write_text(
        package.read_text().replace(f'"version": "{source}"', '"version": "0.0.1"', 1)
    )

    result = run("--check", root=root)

    assert result.returncode == 1
    assert "BAD" in result.stdout
    assert f"bump_version.py {source}" in result.stderr


def test_check_expect_fails_when_files_hold_another_version(root):
    result = run("--check", "--expect", "99.0.0", root=root)
    assert result.returncode == 1


@pytest.mark.parametrize("bad", ["1.2", "1.2.3-rc.1", "latest"])
def test_rejects_non_release_versions(root, bad):
    result = run(bad, root=root)
    assert result.returncode == 2
    assert "X.Y.Z" in result.stderr


def test_accepts_a_leading_v(root):
    assert run("v1.2.3", root=root).returncode == 0
    assert run("--check", "--expect", "1.2.3", root=root).returncode == 0


def test_set_package_lock_version_needs_the_root_entry():
    text = '{\n  "name": "x",\n  "version": "1.0.0",\n  "packages": {}\n}\n'
    with pytest.raises(SystemExit, match='packages\\[""\\]'):
        bump_version.set_package_lock_version(text, "2.0.0")
