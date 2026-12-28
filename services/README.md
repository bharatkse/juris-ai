# services/

Deployable applications, each with its own Dockerfile and dependencies.

- [`backend/`](backend/): the FastAPI backend. Source, tests, scripts, Alembic config and
  the Poetry project. Setup: [`backend/CONTRIBUTING.md`](backend/CONTRIBUTING.md).
- [`mcp-gateway/`](mcp-gateway/): the MCP gateway between the backend and MCP servers.
  Its own Poetry project; imports nothing from the backend.
- [`mcp-sandbox-messaging/`](mcp-sandbox-messaging/): the sandbox messaging MCP server
  behind the MCP gateway in development and for the live messaging tests ([`services/backend/docs/testing/messaging-live-test.md`](backend/docs/testing/messaging-live-test.md)).
  Development and test only, independent of the backend, never part of the app image.

Libraries the services depend on live in [`packages/`](../packages/).
