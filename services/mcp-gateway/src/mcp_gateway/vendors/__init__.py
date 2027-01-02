"""
Every integration we have built. A new one is a package in here, a line below
and a server in registry/servers.yaml (README.md, "Adding an integration").
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from mcp_gateway.connections.build import Builder
from mcp_gateway.vendors.google.gmail.build import build_gmail

INTEGRATIONS: Mapping[str, Builder] = MappingProxyType({"gmail": build_gmail})
