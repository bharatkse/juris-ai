# servers/

- [`backend/`](backend/): the FastAPI backend. Source, tests, scripts, Alembic config and
  the Poetry project. Setup: [`backend/CONTRIBUTING.md`](backend/CONTRIBUTING.md).
- [`rag_pipeline/`](rag_pipeline/): the RAG pipeline as an installable package
  (`rag-pipeline`): chunking and ingestion, embeddings, the pgvector and full-text stores,
  hybrid retrieval with reranking, and retrieval evaluation. It imports nothing from the
  backend; the backend depends on it (a path dependency) and injects what it needs
  through ports. See [`rag_pipeline/README.md`](rag_pipeline/README.md).
- [`tools/`](tools/): standalone dev and test tools, each with its own Dockerfile and
  dependencies, independent of the backend (e.g. `sandbox_mcp/`, the sandbox messaging MCP server).
