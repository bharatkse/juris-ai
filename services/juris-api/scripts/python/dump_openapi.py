"""
Write the API's OpenAPI document for the web client.

Builds the spec in process (``app.openapi()``, the same document /openapi.json
serves; no running server, database or network), then rewrites it the way
clients/web consumes it: paths relative to ``/api/v1``, which becomes the
document's server URL. ``info.version`` is pinned to the API version rather
than the deployment's APP_VERSION, so a release bump doesn't change the
checked-in file.

Run: make openapi-dump
     (PYTHONPATH=src python scripts/python/dump_openapi.py [--output PATH])
"""

from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
from typing import Any

from main import app

API_PREFIX = "/api/v1"
API_VERSION = "v1"
DEFAULT_OUTPUT = Path(__file__).resolve().parents[4] / "clients/web/openapi/openapi.json"


def web_client_spec(spec: dict[str, Any]) -> dict[str, Any]:
    """
    The served spec, relative to /api/v1. Fails on a path outside the prefix:
    the web client has no server URL for it.
    """

    out = copy.deepcopy(spec)
    outside = [path for path in out["paths"] if not path.startswith(API_PREFIX + "/")]
    if outside:
        raise SystemExit(f"paths outside {API_PREFIX}: {outside}")

    out["paths"] = {path.removeprefix(API_PREFIX): item for path, item in out["paths"].items()}
    out["servers"] = [{"url": API_PREFIX}]
    out["info"]["version"] = API_VERSION
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1] if __doc__ else None)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    document = json.dumps(web_client_spec(app.openapi()), indent=2, ensure_ascii=False)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(document + "\n", encoding="utf-8")
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
