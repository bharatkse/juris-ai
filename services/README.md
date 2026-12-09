# services/

Deployable applications, each with its own Dockerfile and dependencies.

- [`backend/`](backend/): the FastAPI backend. Source, tests, scripts, Alembic config and
  the Poetry project. Setup: [`backend/CONTRIBUTING.md`](backend/CONTRIBUTING.md).
- [`mcp-sandbox-messaging/`](mcp-sandbox-messaging/): the sandbox messaging MCP server
  for the live messaging tests ([`services/backend/docs/testing/messaging-live-test.md`](backend/docs/testing/messaging-live-test.md)).
  Test-only, independent of the backend, never part of the app image.

Libraries the services depend on live in [`packages/`](../packages/).
