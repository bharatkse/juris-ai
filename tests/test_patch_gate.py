"""Tests for .github/scripts/patch-gate.sh against this repo's own history.

Uses real tags and commits (v0.1.0 and the develop squash merges below), so
it needs a full clone with tags; it skips otherwise.

Run with: make test-root TARGET=tests/test_patch_gate.py
"""

import subprocess

import pytest
from gh_stub import REPO_ROOT

SCRIPT = REPO_ROOT / ".github" / "scripts" / "patch-gate.sh"

# develop history: #99 (fix, with migrations/locks unchanged) -> #100 (docs).
FIX_99 = "9c06eb1f"
DOCS_100 = "9b297db9"
# #109: adds migrations and changes both poetry.lock files since v0.1.0.
FEAT_109 = "8b4b286a"


def has(ref):
    return (
        subprocess.run(
            ["git", "rev-parse", "-q", "--verify", f"{ref}^{{commit}}"],
            cwd=REPO_ROOT,
            capture_output=True,
        ).returncode
        == 0
    )


pytestmark = pytest.mark.skipif(
    not all(has(ref) for ref in ("v0.1.0", FIX_99, DOCS_100, FEAT_109)),
    reason="needs the full history and tags",
)


def gate(*args):
    return subprocess.run(
        [SCRIPT, *args], cwd=REPO_ROOT, capture_output=True, text=True, timeout=60
    )


def test_patch_with_dependencies_and_migrations_fails_and_names_them():
    result = gate("0.1.1", FEAT_109)  # base: v0.1.0, the previous 0.1.x

    assert result.returncode == 1
    first_line = result.stderr.splitlines()[0]
    assert first_line.startswith("::error::Patch gate: 0.1.1 is a PATCH release")
    assert "Re-run Cut Release with force_minor: true." in first_line
    assert "services/backend/poetry.lock  (dependencies)" in result.stderr
    assert "migrations/versions/" in result.stderr
    assert "(database migration)" in result.stderr


def test_annotation_caps_the_file_list():
    first_line = gate("0.1.1", FEAT_109).stderr.splitlines()[0]
    assert ", and " in first_line and " more)" in first_line


def test_patch_without_gated_changes_passes():
    result = gate("0.2.1", DOCS_100, FIX_99)

    assert result.returncode == 0, result.stderr
    assert "changes no dependencies" in result.stdout


@pytest.mark.parametrize("version", ["0.2.0", "1.0.0", "v0.3.0"])
def test_minor_and_major_releases_skip(version):
    result = gate(version, FEAT_109)
    assert result.returncode == 0
    assert "skipped" in result.stdout


@pytest.mark.parametrize("version", ["0.2.0-rc.13", "sdk-v0.1.1", "latest"])
def test_non_standard_versions_skip(version):
    result = gate(version, FEAT_109)
    assert result.returncode == 0
    assert "isn't a plain X.Y.Z" in result.stdout


def test_missing_previous_release_is_a_usage_error_not_a_pass():
    result = gate("7.7.1", FEAT_109)
    assert result.returncode == 2
    assert "no earlier v7.7.* release" in result.stderr


def test_unknown_ref_is_a_usage_error():
    result = gate("0.1.1", "no-such-ref")
    assert result.returncode == 2
