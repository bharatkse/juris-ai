"""
The pinned hash of a tool definition.

Covers what the model and the caller act on: name, description and input
and output schemas. Everything else a server sends about a tool (title,
annotations, icons, ``_meta``) is unpinned, so ``pinned_definition`` drops it
before a definition is passed on.

To print the hashes of a running server, for review before registering it:
``python -m mcp_gateway.registry.schema_hash http://localhost:8765/mcp``
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys

from mcp import Client
from mcp.types import Tool


def pinned_definition(tool: Tool) -> Tool:
    return Tool(
        name=tool.name,
        description=tool.description,
        input_schema=tool.input_schema,
        output_schema=tool.output_schema,
    )


def tool_schema_hash(tool: Tool) -> str:
    canonical = json.dumps(
        {
            "name": tool.name,
            "description": tool.description,
            "input_schema": tool.input_schema,
            "output_schema": tool.output_schema,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


async def _print_hashes(url: str) -> None:
    async with Client(url) as client:
        for tool in (await client.list_tools()).tools:
            print(f"{tool.name}: {tool_schema_hash(tool)}")


if __name__ == "__main__":
    asyncio.run(_print_hashes(sys.argv[1]))
