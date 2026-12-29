# packages/

Installable libraries that the services in [`services/`](../services/) depend on.

- [`rag/`](rag/): **juris-rag** (import `juris_rag`): chunking and ingestion, embeddings,
  the pgvector and full-text stores, hybrid retrieval with reranking, and retrieval
  evaluation. See [`rag/README.md`](rag/README.md).

Rules for everything here:

- **A package never imports a service.** It imports nothing from `services/juris-api`
  (no `core`, `config`, `adapters`, `application`, `agentic`, `api`, `wiring`). What it
  needs from its host is a port (a `Protocol`) that the host implements and injects.
  Each package's import-linter contract enforces this (`make rag-lint-imports`).
- **Each package has its own `pyproject.toml` and `poetry.lock`**, and CI tests it on
  its own, from its own lock, without the backend installed (`juris-rag.yaml`).
- **Services depend on a package as a Poetry path dependency**, for example in
  `services/juris-api/pyproject.toml`:
  `juris-rag = { path = "../../packages/rag", develop = true }`.
  Locally, `make poetry-install` installs it editable into the shared root `.venv`.
  Never run `poetry install --sync` from a package directory against that venv: it
  removes the backend's dependencies.
