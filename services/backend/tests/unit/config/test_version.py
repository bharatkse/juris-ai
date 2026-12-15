"""Unit tests for the app version (config/version.py) and its settings defaults."""

from __future__ import annotations

import tomllib
from collections.abc import Iterator
from pathlib import Path

import pytest

from config import AppSettings
from config import version as version_module
from config.version import FALLBACK_VERSION, PYPROJECT, app_version


@pytest.fixture(autouse=True)
def fresh_version_cache() -> Iterator[None]:
    app_version.cache_clear()
    yield
    app_version.cache_clear()


@pytest.fixture
def no_env_version(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("APP_VERSION", raising=False)
    monkeypatch.delenv("OTEL_APP_VERSION", raising=False)


def pyproject_version() -> str:
    with PYPROJECT.open("rb") as file:
        return str(tomllib.load(file)["project"]["version"])


def test_pyproject_is_the_backends_own() -> None:
    assert PYPROJECT == Path(__file__).resolve().parents[3] / "pyproject.toml"


def test_source_checkout_reads_pyproject() -> None:
    assert app_version() == pyproject_version()


def test_no_pyproject_falls_back_without_failing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(version_module, "PYPROJECT", tmp_path / "missing.toml")
    assert app_version() == FALLBACK_VERSION


@pytest.mark.parametrize(
    "content",
    ["not toml [[[", "[project]\nname = 'x'\n", "[project]\nversion = 3\n", "[tool.x]\n"],
)
def test_unusable_pyproject_falls_back(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, content: str
) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(content)
    monkeypatch.setattr(version_module, "PYPROJECT", pyproject)

    assert app_version() == FALLBACK_VERSION


@pytest.mark.usefixtures("no_env_version")
def test_settings_default_to_the_package_version() -> None:
    settings = AppSettings(_env_file=None)  # type: ignore[call-arg]

    assert settings.APP_VERSION == app_version()
    assert settings.OTEL_APP_VERSION == settings.APP_VERSION


@pytest.mark.usefixtures("no_env_version")
def test_env_app_version_wins_and_otel_follows_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The image sets APP_VERSION to its exact build (e.g. an rc)."""
    monkeypatch.setenv("APP_VERSION", "0.2.0-rc.13")

    settings = AppSettings(_env_file=None)  # type: ignore[call-arg]

    assert settings.APP_VERSION == "0.2.0-rc.13"
    assert settings.OTEL_APP_VERSION == "0.2.0-rc.13"


@pytest.mark.usefixtures("no_env_version")
def test_empty_env_app_version_means_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    """A local image build passes an empty APP_VERSION build arg."""
    monkeypatch.setenv("APP_VERSION", "")

    settings = AppSettings(_env_file=None)  # type: ignore[call-arg]

    assert settings.APP_VERSION == app_version()
    assert settings.OTEL_APP_VERSION == app_version()


@pytest.mark.usefixtures("no_env_version")
def test_explicit_otel_version_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTEL_APP_VERSION", "otel-custom")

    settings = AppSettings(_env_file=None)  # type: ignore[call-arg]

    assert settings.OTEL_APP_VERSION == "otel-custom"
    assert settings.APP_VERSION == app_version()
