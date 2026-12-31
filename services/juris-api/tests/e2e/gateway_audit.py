"""
The throwaway Postgres server of the gateway's own tests, loaded from
services/mcp-gateway: the two projects don't import each other.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_FILE = Path(__file__).resolve().parents[3] / "mcp-gateway" / "tests" / "audit_database.py"
_spec = importlib.util.spec_from_file_location("gateway_audit_database", _FILE)
assert _spec is not None and _spec.loader is not None
_module = importlib.util.module_from_spec(_spec)
# Where dataclasses looks its module up.
sys.modules[_spec.name] = _module
_spec.loader.exec_module(_module)

PostgresServer = _module.PostgresServer
postgres_server = _module.postgres_server
