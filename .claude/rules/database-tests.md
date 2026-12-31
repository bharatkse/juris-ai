---
paths:
  - "services/juris-api/tests/e2e/**"
  - "services/juris-api/tests/smoke/**"
---

# Tests on the real database

- Run them through `make` only. For one file: `make test-path TARGET=tests/e2e/test_x.py`,
  one call after another (each migrates the test database first).
- Each test has its own event loop: `await dispose_engine()` before and after a
  test that opens sessions without the `e2e_client` fixture, and
  `admin_engine.dispose()` if it uses the admin role.
- To test a migration or a change someone shouldn't make, do it in a transaction
  and roll it back.
- Purge and cleanup tests limit themselves to their own conversations
  (`tests/e2e/deletion_helpers.py` `Scope`).
