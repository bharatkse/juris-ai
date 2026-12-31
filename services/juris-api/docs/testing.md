# Test environment

What each test suite reads from the environment. Live messaging tests have
their own page: [`testing/messaging-live-test.md`](testing/messaging-live-test.md).

## Unit tests never read `.env`

`make test-unit` (and `make test-cov`) give the same result with or without
`services/juris-api/.env`. Before any app module is imported, the top-level
`services/juris-api/conftest.py` sets:

| Variable | Value |
|---|---|
| `SETTINGS_ENV_FILE` | empty: settings read no `.env` file (`config/base.py`) |
| `ENVIRONMENT` | `testing` |
| `SECRET_KEY`, `JWT_SECRET_KEY` | fixed dummy values |
| `DB_HOST`, `DB_PORT`, `DB_NAME` | `localhost`, `5432`, `juris_ai_unit_test` (no unit test connects) |
| `DB_USER`, `DB_PASSWORD`, `APP_DB_USER`, `APP_DB_PASSWORD` | dummy values |
| `REDIS_HOST`, `SEARXNG_BASE_URL` | `localhost`, `http://localhost:8080` |
| `LANGSMITH_TRACING` | `false` |

In every suite, also the ones below, `COMPLIANCE_HASH_KEYS` and
`PURGE_CHAIN_KEYS` are fixed test keys and the `_FILE` variables are empty.

It also unsets every provider key, `BRAVE_API_KEY` and
`LANGSMITH_API_KEY`, so no test can reach a provider with a real key. A unit
test that needs a key or a setting passes it explicitly.

## Suites with a database still read `.env`

`make test`, `test-smoke`, `test-e2e`, `test-timing`,
`test-rag-off`, `test-path` and `test-live-messaging` run pytest with
`TEST_READS_DOTENV=1` (`PYTEST_DB` in the Makefile): the isolation above is
skipped and `.env` supplies what the command line doesn't. Locally that is
the DB credentials (`DB_USER`, `DB_PASSWORD`, `APP_DB_USER`,
`APP_DB_PASSWORD`) and the secrets (`SECRET_KEY`, `JWT_SECRET_KEY`). The
make targets set the rest:

- `DB_NAME`: `<DB_NAME from .env>_test`, created and migrated by
  `make test-db` (never the dev database; `tests/db_guard.py` refuses any
  name that doesn't match `TEST_DATABASE_PATTERN`).
  `make alembic-revision-test-db msg="..."` generates a migration from it, after
  bringing it to the current head, so the dev database isn't needed. It refuses a
  name that doesn't end in `_test`.
- `DB_HOST`, `REDIS_HOST`, `LLM_LOCAL_BASE_URL`,
  `OTEL_EXPORTER_OTLP_ENDPOINT`: `localhost` (`TEST_ENV`).

E2E makes no real LLM calls (the autouse `hermetic_llm` fixture), so it
needs no provider key.

With RAG on, the e2e tests share one loaded copy of the embedding model and the
reranker (`tests/e2e/shared_models.py`); everything else is built per test. Mark a
test `real_model_loading` if it must load them as the app does.

## CI

`integration-tests.yaml` runs e2e and the timing tests on every pull request
into `develop`, and again on the merge. A pull request that only touches `docs/`,
`services/juris-api/docs/`, `clients/` or `.claude/` skips them
(`.github/scripts/e2e_gate.py`; the merge never does). `e2e-gate` passes only if
they passed or were rightly skipped. `ci.yml`'s API Contract job checks on every
run that the web client's OpenAPI file and types match the API. Smoke runs only after the merge, so run
`make test-smoke` before opening a pull request that could affect it. There is no `.env`, so it sets
`TEST_READS_DOTENV=1` (without it the unit suite's dummy settings replace the
workflow's, SQLite included) and every value as an explicit env var: `DB_HOST=localhost`, `DB_PORT=5432`, `DB_USER`, `DB_PASSWORD`,
`DB_NAME=juris_ai_test`, `APP_DB_USER`, `APP_DB_PASSWORD`,
`REDIS_HOST=localhost`, and dummy values for `SECRET_KEY`, `JWT_SECRET_KEY`
and `GROQ_API_KEY`. It uses no repository secret.

Both suites stop before their first test unless the app's engines connect to
Postgres on a disposable database (`tests/db_guard.py`).
