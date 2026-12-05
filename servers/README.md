# servers/

- [`backend/`](backend/): the FastAPI backend. Source, tests, scripts, Alembic config and
  the Poetry project. Setup: [`backend/CONTRIBUTING.md`](backend/CONTRIBUTING.md).
- [`tools/`](tools/): standalone dev and test tools, each with its own Dockerfile and
  dependencies, independent of the backend (e.g. `sandbox_mcp/`, the sandbox messaging MCP server).
