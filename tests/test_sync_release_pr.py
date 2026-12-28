"""Tests for .github/scripts/sync-release-pr.sh's CHANGELOG.md lookup.

develop may not have a CHANGELOG.md yet: a 404 must compare as an empty file.
Any other API failure must fail the step, not pass for "no changelog". Runs
against the stub `gh` in tests/gh_stub.py, which fails the way the real gh
does (exit 1, error JSON on stdout, ``gh: <message> (HTTP <status>)`` on
stderr).

Run with: .venv/bin/pytest tests/test_sync_release_pr.py
"""

import base64
import json
from pathlib import Path

import pytest
from gh_stub import API_ERRORS, REPO_ROOT, http_error, not_found, run_with_stub_gh

SCRIPT = REPO_ROOT / ".github" / "scripts" / "sync-release-pr.sh"

REPO = "bharatkse/juris-ai"
VERSION = "0.2.0"
DEVELOP_SHA = "5555555555555555555555555555555555555555"
BRANCH = f"release/sync-v{VERSION}"

CHANGELOG_PATH = f"repos/{REPO}/contents/CHANGELOG.md?ref={DEVELOP_SHA}"
CHANGELOG = "# CHANGELOG\n\n## v0.2.0\n\n- First release.\n"


def github_content(text):
    """Base64 the way the contents API returns it (wrapped lines)."""
    return base64.encodebytes(text.encode()).decode()


def package_json(version):
    return f'{{\n  "name": "@juris-ai/web",\n  "version": "{version}",\n  "private": true\n}}\n'


def package_lock(version):
    return (
        "{\n"
        '  "name": "@juris-ai/web",\n'
        f'  "version": "{version}",\n'
        '  "lockfileVersion": 3,\n'
        '  "packages": {\n'
        '    "": {\n'
        '      "name": "@juris-ai/web",\n'
        f'      "version": "{version}",\n'
        '      "dependencies": {"react": "^19.0.0"}\n'
        "    },\n"
        '    "node_modules/react": {\n'
        '      "version": "19.0.0"\n'
        "    }\n"
        "  }\n"
        "}\n"
    )


def routes(changelog_response, web_version=VERSION):
    contents = f"repos/{REPO}/contents"
    return {
        "PR list": {"stdout": ""},
        f"GET repos/{REPO}/git/ref/heads/develop": {"stdout": DEVELOP_SHA},
        f"GET {contents}/services/juris-api/pyproject.toml?ref={DEVELOP_SHA}": {
            "stdout": github_content(
                f'[project]\nname = "juris-ai"\nversion = "{VERSION}"\n'
            )
        },
        f"GET {contents}/clients/web/package.json?ref={DEVELOP_SHA}": {
            "stdout": github_content(package_json(web_version))
        },
        f"GET {contents}/clients/web/package-lock.json?ref={DEVELOP_SHA}": {
            "stdout": github_content(package_lock(web_version))
        },
        f"GET {CHANGELOG_PATH}": changelog_response,
        # Step 3: create the sync branch, commit, open the PR.
        f"GET repos/{REPO}/git/ref/heads/{BRANCH}": not_found(),
        f"POST repos/{REPO}/git/refs": {"stdout": "{}"},
        "GRAPHQL": {"stdout": "https://github.com/bharatkse/juris-ai/commit/abc"},
        "PR create": {"stdout": "https://github.com/bharatkse/juris-ai/pull/99"},
    }


def run_sync(tmp_path, changelog_response, local_changelog, web_version=VERSION):
    changelog_file = tmp_path / "CHANGELOG.md"
    changelog_file.write_text(local_changelog)

    return run_with_stub_gh(
        tmp_path,
        [SCRIPT, VERSION, changelog_file, "https://example.test/run/1"],
        routes(changelog_response, web_version),
        env={"GH_REPO": REPO, "GH_TOKEN": "stub"},
        cwd=REPO_ROOT,
    )


def opened_pr(calls):
    return any(call[:2] == ["pr", "create"] for call in calls)


def touched_branch(calls):
    """Step 3 started: the sync branch was looked up, created or reset."""
    return any(call[0] == "api" and BRANCH in " ".join(call) for call in calls)


def test_missing_changelog_compares_as_empty(tmp_path):
    """404 on develop + an empty release changelog: nothing to sync."""
    result, calls = run_sync(tmp_path, not_found(), local_changelog="")

    assert result.returncode == 0, result.stderr
    assert "no sync PR needed" in result.stdout
    assert not touched_branch(calls)


def test_missing_changelog_proceeds_to_open_the_sync_pr(tmp_path):
    """404 on develop + a real release changelog: the sync PR is opened."""
    result, calls = run_sync(tmp_path, not_found(), local_changelog=CHANGELOG)

    assert result.returncode == 0, result.stderr
    assert "Could not read CHANGELOG.md" not in result.stderr
    assert opened_pr(calls)


def test_existing_changelog_is_decoded_and_compared(tmp_path):
    result, calls = run_sync(
        tmp_path, {"stdout": github_content(CHANGELOG)}, local_changelog=CHANGELOG
    )

    assert result.returncode == 0, result.stderr
    assert "no sync PR needed" in result.stdout
    assert not touched_branch(calls)


@pytest.mark.parametrize("status, message", API_ERRORS)
@pytest.mark.parametrize("local_changelog", ["", CHANGELOG])
def test_other_lookup_errors_fail_instead_of_meaning_no_changelog(
    tmp_path, status, message, local_changelog
):
    """
    A real API error fails the step with gh's message. It must not pass for
    "no changelog": with an empty release changelog that would wrongly skip
    the sync, and with a real one it would open a PR on a guess.
    """
    result, calls = run_sync(
        tmp_path, http_error(status, message), local_changelog=local_changelog
    )

    assert result.returncode != 0
    assert "Could not read CHANGELOG.md on develop" in result.stderr
    assert f"(HTTP {status})" in result.stderr
    assert "no sync PR needed" not in result.stdout
    assert not touched_branch(calls)
    assert not opened_pr(calls)


def commit_files(calls):
    """The files the createCommitOnBranch payload writes, decoded."""
    graphql = next(call for call in calls if call[:2] == ["api", "graphql"])
    payload = json.loads(Path(graphql[graphql.index("--input") + 1]).read_text())
    additions = payload["variables"]["input"]["fileChanges"]["additions"]
    return {a["path"]: base64.b64decode(a["contents"]).decode() for a in additions}


def test_stale_web_version_opens_the_sync_pr(tmp_path):
    """pyproject and CHANGELOG.md already match, but the web files don't."""
    result, calls = run_sync(
        tmp_path,
        {"stdout": github_content(CHANGELOG)},
        local_changelog=CHANGELOG,
        web_version="0.1.0",
    )

    assert result.returncode == 0, result.stderr
    assert opened_pr(calls)


def test_sync_commit_sets_every_version_file(tmp_path):
    result, calls = run_sync(
        tmp_path, not_found(), local_changelog=CHANGELOG, web_version="0.1.0"
    )

    assert result.returncode == 0, result.stderr
    files = commit_files(calls)
    assert set(files) == {
        "services/juris-api/pyproject.toml",
        "clients/web/package.json",
        "clients/web/package-lock.json",
        "CHANGELOG.md",
    }
    assert json.loads(files["clients/web/package.json"])["version"] == VERSION
    lock = json.loads(files["clients/web/package-lock.json"])
    assert lock["version"] == lock["packages"][""]["version"] == VERSION
    # Only the root package's version moves, never a dependency's.
    assert lock["packages"]["node_modules/react"]["version"] == "19.0.0"
    assert files["CHANGELOG.md"] == CHANGELOG
