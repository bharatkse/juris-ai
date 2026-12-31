"""
The API's retention keys: where they come from, that a problem never stops the
API and never shows a key, and the script that creates them.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from juris_crypto import load_keyring

from application.services.compliance_hash import ComplianceHasher
from config.compliance import ComplianceSettings
from config.settings import Settings, get_settings
from core.enums import EnvironmentEnum
from wiring.cli import compliance_hashes
from wiring.factories.retention import load_retention_keys

BACKEND = Path(__file__).resolve().parents[3]
KEY_A, KEY_B = (base64.b64encode(hashlib.sha256(name).digest()).decode() for name in (b"a", b"b"))


def _settings(environment: EnvironmentEnum = EnvironmentEnum.TESTING, **values: object) -> Settings:
    unset = {
        name: None
        for key in ("COMPLIANCE_HASH_KEYS", "PURGE_CHAIN_KEYS")
        for name in (key, f"{key}_FILE")
    }
    settings = get_settings()
    return settings.model_copy(
        update={
            "app": settings.app.model_copy(update={"ENVIRONMENT": environment}),
            "compliance": ComplianceSettings(**{**unset, **values}),  # type: ignore[arg-type]
        }
    )


def _files(tmp_path: Path, hashes: str = KEY_A, chain: str = KEY_B) -> dict[str, Path]:
    files = {
        "COMPLIANCE_HASH_KEYS_FILE": tmp_path / "hashes",
        "PURGE_CHAIN_KEYS_FILE": tmp_path / "chain",
    }
    for file, key in zip(files.values(), (hashes, chain), strict=True):
        file.write_text(f"k-1 {key}\n")
    return files


@pytest.mark.parametrize("environment", list(EnvironmentEnum))
def test_files_work_everywhere(tmp_path: Path, environment: EnvironmentEnum) -> None:
    keys = load_retention_keys(_settings(environment, **_files(tmp_path)))

    assert keys.hashes is not None
    assert keys.chain is not None


def test_a_variable_works_without_a_file_and_only_in_development(tmp_path: Path) -> None:
    values = {
        "COMPLIANCE_HASH_KEYS": f"k-1 {KEY_A}",
        # What the compose file names, though nothing was set up.
        "COMPLIANCE_HASH_KEYS_FILE": tmp_path / "missing",
        "PURGE_CHAIN_KEYS": f"k-1 {KEY_B}",
    }

    assert load_retention_keys(_settings(**values)).hashes is not None
    production = load_retention_keys(_settings(EnvironmentEnum.PRODUCTION, **values))
    assert (production.hashes, production.chain) == (None, None)


@pytest.mark.parametrize(
    ("hashes", "chain", "loaded"),
    [
        (KEY_A, KEY_A, (False, False)),  # must differ
        ("not-a-key-SECRET", KEY_B, (False, True)),
        (KEY_A, "", (True, False)),
    ],
)
def test_a_problem_is_logged_without_the_key_and_stops_nothing(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    hashes: str,
    chain: str,
    loaded: tuple[bool, bool],
) -> None:
    with caplog.at_level(logging.ERROR):
        keys = load_retention_keys(_settings(**_files(tmp_path, hashes, chain)))

    assert (keys.hashes is not None, keys.chain is not None) == loaded
    assert [record.levelno for record in caplog.records] == [logging.ERROR]
    for secret in (KEY_A, KEY_B, "SECRET"):
        assert secret not in caplog.text


def test_nothing_set_leaves_hashes_out(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.ERROR):
        keys = load_retention_keys(_settings())

    assert (keys.hashes, keys.chain) == (None, None)
    assert len(caplog.records) == 2
    assert ComplianceHasher(keys.hashes).of_text("a message", field="message_hash") == {}


def test_a_hash_names_its_key_and_an_old_key_still_gives_the_same_one() -> None:
    old = load_keyring(purpose="test", file=None, value=f"old {KEY_A}")
    rotated = load_keyring(purpose="test", file=None, value=f"new {KEY_B}; old {KEY_A}")

    before = ComplianceHasher(old).of_text("yes", field="message_hash")
    after = ComplianceHasher(rotated).of_text("yes", field="message_hash")

    assert (before["hash_key_id"], after["hash_key_id"]) == ("old", "new")
    assert before["message_hash"] != after["message_hash"]


def test_the_setup_script_keeps_the_keys_that_exist(tmp_path: Path) -> None:
    def setup() -> dict[str, str]:
        subprocess.run(
            ["bash", str(BACKEND / "scripts/bash/setup_retention_keys.sh")],
            env={**os.environ, "SECRETS_DIR": str(tmp_path), "PYTHON": sys.executable},
            check=True,
            capture_output=True,
        )
        return {file.name: file.read_text() for file in tmp_path.iterdir()}

    first = setup()

    assert set(first) == {"compliance_hash_keys", "purge_chain_keys"}
    assert setup() == first
    assert {(file.stat().st_mode & 0o777) for file in tmp_path.iterdir()} == {0o600}
    keys = load_retention_keys(
        _settings(
            EnvironmentEnum.PRODUCTION,
            COMPLIANCE_HASH_KEYS_FILE=tmp_path / "compliance_hash_keys",
            PURGE_CHAIN_KEYS_FILE=tmp_path / "purge_chain_keys",
        )
    )
    assert keys.hashes is not None
    assert keys.chain is not None


@pytest.mark.parametrize(
    ("problem", "message"),
    [
        ("missing", "no backup file"),
        ("old", "older than 24 hours"),
        ("unreadable", "can't read the backup"),
        ("other database", "not one of the-database"),
        ("no table", "no compliance log"),
    ],
)
def test_a_backup_that_does_not_fit_is_refused(tmp_path: Path, problem: str, message: str) -> None:
    backup, tool = tmp_path / "backup", tmp_path / "pg_restore"
    if problem != "missing":
        backup.write_bytes(b"PGDMP")
    if problem == "old":
        yesterday = time.time() - 25 * 3600
        os.utime(backup, (yesterday, yesterday))
    name = "another" if problem == "other database" else "the-database"
    tool.write_text(
        f"#!/bin/sh\necho ';     dbname: {name}'\nexit {1 if problem == 'unreadable' else 0}\n"
    )
    tool.chmod(0o755)

    with pytest.raises(compliance_hashes.ConversionRefusedError, match=message):
        compliance_hashes.read_backup(backup, database="the-database", pg_restore=[str(tool)])
