"""The app version that /health, the OpenAPI document and OpenTelemetry report.

Resolution, first hit wins:

1. ``APP_VERSION`` in the environment (a settings override, not read here).
   The release image always sets it, to the exact build, e.g. ``0.2.0-rc.13``
   (``docker/server/Dockerfile``, ``publish-image.yaml``): a release is a
   promoted rc, and its pyproject.toml still holds the *previous* release
   because the version bump reaches develop afterwards, in the release sync PR.
   A local image build sets it empty, which counts as unset.
2. ``[project].version`` in services/juris-api/pyproject.toml, beside ``src/``.
   The image copies it to the same place (``/juris_api/pyproject.toml`` next
   to ``/juris_api/src``).
3. ``0.0.0-dev``, so a run without either never fails to start over a
   version string.

There is deliberately no ``importlib.metadata`` lookup: the backend is a
Poetry ``package-mode = false`` project, never installed as a distribution,
so it could only ever miss, or pick up an unrelated distribution that
happens to be called ``backend``.
"""

from __future__ import annotations

import tomllib
from functools import cache
from pathlib import Path

FALLBACK_VERSION = "0.0.0-dev"

# src/config/version.py -> services/juris-api/pyproject.toml (or, in the image,
# /juris_api/src/config/version.py -> /juris_api/pyproject.toml)
PYPROJECT = Path(__file__).resolve().parents[2] / "pyproject.toml"


def _from_pyproject(path: Path) -> str | None:
    try:
        with path.open("rb") as file:
            version = tomllib.load(file)["project"]["version"]
    except (OSError, tomllib.TOMLDecodeError, KeyError, TypeError):
        return None
    return version if isinstance(version, str) and version else None


@cache
def app_version() -> str:
    """The backend's version, without the environment override (see module doc)."""
    return _from_pyproject(PYPROJECT) or FALLBACK_VERSION
