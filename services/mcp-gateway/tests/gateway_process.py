"""
A whole gateway process with the tests' policy, for tests that need two of them
or need one to die: ``gateway_process.py <port>``. Settings: the environment.
"""

from __future__ import annotations

import sys

import uvicorn
from harness import POLICY

from mcp_gateway.api.app import create_app
from mcp_gateway.config import GatewaySettings

if __name__ == "__main__":
    app = create_app(GatewaySettings(), policy=POLICY)  # type: ignore[call-arg]
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_config=None)
