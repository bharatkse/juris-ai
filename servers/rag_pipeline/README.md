# rag_pipeline — Juris-AI's RAG pipeline

## Purpose

`rag_pipeline` owns the **RAG data plane**: turning the legal-document
corpus into searchable representations and retrieving relevant chunks for
agents. It is an installable Poetry package (`rag-pipeline`,
`src/rag_pipeline/`), separate from the backend (`servers/backend/`): it
does not execute agents, call an LLM, manage conversation state, or own a
database schema.

**It imports nothing from the backend.** What it needs from its host is a
port (`rag_pipeline.ports`, `rag_pipeline.protocols`), which the backend
implements and injects from its composition root (`servers/backend/src/wiring/`).
Configuration (models, rerank limits, cache TTL) is passed in by the
caller; there is no `os.getenv` in the package. Both directions are
enforced by import-linter (this package's `pyproject.toml`, and the
backend's: only `wiring/` and three RAG application services may import
`rag_pipeline`).

## Public API

What the backend may import (`tests/unit/wiring/test_rag_public_api.py` in
the backend checks it); every other module is internal:

| Module | What |
|---|---|
| `rag_pipeline` | Models (`Chunk`, `RetrievalResult`, `EmbeddingMetadata`, `IndexedRepresentation`, …), ingestion (`DocumentSource`, `IngestionChunk`, `FileParser`, `IngestionPipeline`), `SentenceTransformerEmbeddingProvider`, `CachingEmbeddingProvider`, `CrossEncoderReranker`, `HybridRetriever`, `RAGIndexer`, `ChunkMapper`, `PgVectorStore`, `PostgresKeywordStore`, the protocols the host implements, `DEFAULT_EMBEDDING_MODEL`/`_DIMENSION` |
| `rag_pipeline.errors` | The package's error hierarchy (`RAGError`, `EmbeddingError`, `RetrievalUnavailableError`, `RerankError`, `VectorStoreError`, `IngestionError` and its subclasses) |
| `rag_pipeline.ports` | Ports the host implements (below) |
| `rag_pipeline.evaluation` | Retrieval evaluation: golden datasets, metrics (MRR, precision@k, recall@k, `FaithfulnessMetric`), the runner, `ModeCheckedRetriever`, `RetrievalQualityGate` |

Importing the package loads no model and imports neither torch nor
sentence-transformers; the models load on first use.

## How the backend wires it

The backend builds the pipeline in one place,
`servers/backend/src/wiring/factories/rag.py`, and only when RAG is on:
`wiring/rag_runtime.py` (`RagRuntime`) is the single guard, and with
`RAG_ENABLED=false` the app never imports `rag_pipeline`.

| Port (`rag_pipeline.ports` / `.protocols`) | Backend implementation |
|---|---|
| `RetrievalRepositoryFactory` (+ `ChunkRow`, `EmbeddingRow`) | `wiring/rag_persistence.py`: `RAGRetrievalRepository` (the SQL, in `adapters/persistence/`), one app-role session per query |
| `RAGIndexPersistenceProtocol` | `application/services/rag_index_persistence.py`, wrapped by `wiring/rag_errors.py` `IndexPersistenceErrors` |
| `ContentSanitizer` | `core/security/content_sanitizer.py` `SecuritySanitizer` (also used by the web and parser tools), wrapped by `SanitizerErrors` |
| `EmbeddingCache` | the shared cache (`adapters/cache/`, Redis failing open) |
| `RetrievalMetrics`, `CacheMetrics`, `SpanFactory` | `adapters/observability/` metrics and `tracing.span` |
| `RemainingSeconds` | `core.deadline.remaining_seconds` (the chat turn's deadline) |
| `FaithfulnessBackend` (`rag_pipeline.evaluation`) | `agentic/evaluation/judging/` (answer judging stays in the backend) |

Schema, SQLAlchemy models and Alembic migrations stay in the backend (one
migration history). Errors cross the boundary in one place,
`wiring/rag_errors.py`: the pipeline's errors become the backend's
`core/exceptions/rag.py` errors (same status and code as before) at
`LazyHybridRetriever` and `SwitchableEmbeddingProvider`. The backend also
owns its own embedding and retrieval contracts (`core/embeddings.py`,
`core/retrieval.py`), which this package's types satisfy structurally.

### Composition roots (in the backend)

These build the stores with the backend's persistence and settings, so
they live in `servers/backend/`, not here:

- `src/wiring/cli/ingest_offline.py` — offline ingestion
  (`scripts/bash/ingest_offline.sh` wraps it).
- `scripts/python/evaluate_rag_retrieval.py` — the golden-dataset
  retrieval gate (`rag-eval.yaml`); `compare_rag_retrieval.py`,
  `evaluate_rag_retrieval_comparison.py`.

## Running it

From the repository root (the package is installed, editable, in the
shared `.venv` through the backend's path dependency; never run
`poetry install --sync` here against that venv):

```bash
make rag-test         # unit tests, only rag_pipeline/src importable
make rag-lint         # ruff
make rag-lint-imports # import contract: no backend imports
make rag-type-check   # mypy
make rag-eval RAG_EVAL_MODE=full   # golden-dataset gate, against the test DB
```

`make lint`, `make lint-imports`, `make type-check`, `make test`,
`make test-unit` and `make test-rag-off` include the `rag-*` targets. CI
runs the package on its own (its own `poetry.lock` and venv, no backend):
`.github/workflows/rag-pipeline.yaml`.

Ingest a corpus (repository-root-relative path, default `sample_data`):

```bash
servers/backend/scripts/bash/ingest_offline.sh
# or: cd servers/backend && PYTHONPATH=src poetry run python -m wiring.cli.ingest_offline ../rag_pipeline/tests/datasets/rag/raw_datasets
```

Golden datasets and the corpus copy they are written against:
`tests/datasets/rag/evaluation/` and `tests/datasets/rag/raw_datasets/`.

## Module map

| Path (`src/rag_pipeline/`) | Responsibility |
|---|---|
| `models.py` | Canonical RAG domain models (`Chunk`, `EmbeddingRepresentation`, `RetrievalResult`) |
| `embeddings.py` | Concrete embedding-provider implementation (`SentenceTransformerEmbeddingProvider`, `BAAI/bge-small-en-v1.5`) |
| `indexer.py` | Chunk -> embedding -> vector/keyword index orchestration |
| `chunk_mapper.py` | Maps ingestion-layer `IngestionChunk` into the RAG-domain `Chunk` (deterministic chunk IDs, hashed from `source_id`+`sequence`) |
| `hybrid_retriever.py` | Vector + keyword retrieval, RRF fusion, cross-encoder reranking |
| `pgvector_store.py` | pgvector adapter (`VectorStoreProtocol`), over the `RetrievalRepositoryFactory` port |
| `keyword_store.py` | PostgreSQL full-text-search adapter (`KeywordStoreProtocol`), same port |
| `reranker.py` | Cross-encoder second-stage reranker |
| `ports.py` | What the host provides (see above) |
| `errors.py` | The package's error hierarchy |
| `protocols/` | Capability contracts (`embedding_provider`, `vector`, `keyword`, `reranker`, `indexer`, `index_persistence`, `document_ingestion`, `retriever`) |
| `ingestion/` | Document preprocessing: parse -> sanitize -> validate -> chunk (see below) |
| `evaluation/` | Golden-dataset retrieval evaluation and metrics |

Concrete adapters are injected against the protocols — swap a provider
by implementing the protocol, not by changing call sites.

## Ingestion pipeline

Real, confirmed order (`ingestion/pipeline.py::_validated_blocks()`):
parse -> sanitize -> validate -> chunk. The pipeline is a lazy
generator — it never holds a whole document or a full chunk list in
memory.

```mermaid
flowchart TD
    A[Source file<br/>PDF / DOCX / TXT / MD / HTML] --> B["FileParser / TextParser<br/>(ingestion/parsers/)"]
    B -->|"PDF: also resolves document title<br/>(parsers/file.py::_resolve_pdf_title)"| C[ParsedBlock<br/>text + title + sequence]
    C --> D["ContentSanitizer.sanitize_and_scan()<br/>(port; the backend's SecuritySanitizer)"]
    D -->|"block dropped if any threat found<br/>(fail_on defaults to CRITICAL)"| D
    D --> E["ContentValidator.validate()<br/>(ingestion/validator.py)"]
    E -->|invalid block dropped| E
    E --> F["TextChunker.chunk()<br/>(ingestion/chunker.py, per chunking_profile.py)"]
    F --> G[Iterator&lt;IngestionChunk&gt;]
    G --> H["ChunkMapper<br/>(chunk_mapper.py)"]
    H --> I["rag_pipeline.models.Chunk<br/>(title carried in metadata)"]
```

- **Title extraction** happens once, at parse time, only for PDFs
  today (`parsers/file.py::_resolve_pdf_title()` — prefers embedded
  PDF metadata, falls back to filename). It survives through
  `ParsedBlock.title` -> chunking -> `ChunkMapper` into `Chunk`'s
  metadata dict. The `url` key is reserved for web-sourced documents;
  the current ingestion path is file-based.
- **Injection screening** happens immediately after parsing, before
  validation or chunking — the injected `ContentSanitizer` (the backend's
  `SecuritySanitizer`, `servers/backend/src/core/security/content_sanitizer.py`)
  drops the whole block on any detected threat at ingestion time. This
  is a stricter default than the two other call sites that reuse the
  same sanitizer (the backend's `agentic/tools/search_engine/content_fetch.py`
  and `agentic/tools/library/parser.py` withhold only on `CRITICAL`,
  since those paths would rather show degraded content than silently
  drop a user's uploaded file or a whole search result).

Offline entry point: the backend's `src/wiring/cli/ingest_offline.py`, run via
`servers/backend/scripts/bash/ingest_offline.sh`. Persistence of the
resulting chunks/embeddings is owned by the backend's
`application/services/knowledge_chunk_indexing.py` +
`rag_index_persistence.py` — indexing *logic* stays here,
persistence *orchestration* stays in the backend.

## Retrieval pipeline

```mermaid
flowchart TD
    Q[Query] --> EMB["EmbeddingProvider.embed_one()"]
    EMB --> VEC["VectorStore.query()<br/>top fusion_candidates=20"]
    Q --> KW["KeywordStore.query()<br/>top fusion_candidates=20"]
    VEC --> RRF["Reciprocal Rank Fusion<br/>score = Σ 1 / (rrf_k=60 + rank)"]
    KW --> RRF
    RRF --> POOL["Candidate pool<br/>(top fusion_candidates=20 after fusion)"]
    POOL --> RERANK["CrossEncoderReranker<br/>(query, chunk.text) scored jointly"]
    RERANK --> OUT["RetrievalResult[]<br/>(top top_k, default 5)"]
```

`HybridRetriever.retrieve()` (`hybrid_retriever.py`) runs vector and
keyword search concurrently once the query embedding is computed, then
fuses with RRF before reranking. Constants (both overridable per call,
shown at their defaults):

- `DEFAULT_RRF_K = 60` (`rag_rrf_k` in settings) — RRF's smoothing
  constant; higher values flatten the influence of rank differences.
- `DEFAULT_FUSION_CANDIDATES = 20` — how many results each of
  vector/keyword search contributes *before* fusion, and the size of
  the pool handed to the reranker after fusion.
- `top_k` (caller-supplied, default 5 in the evaluation script) — the
  final result count returned after reranking.

Vector and keyword retrieval are otherwise independent: keyword
scoring doesn't know about vector similarity or vice versa; RRF is
what lets a chunk supported by both rankings outrank one supported by
only one.

### Degraded modes

When one component fails, the search runs without it instead of failing
(`HybridRetriever._search()`). Each failure is logged as a warning with
the error type, never the query.

| Failed component | Mode | What runs |
|---|---|---|
| none | `full` | vector + keyword, fused, reranked |
| reranker | `no_rerank` | vector + keyword, fused; RRF scores divided by the best possible RRF score, so they stay in [0, 1] like the reranker's (they reach the agent's prompt as `relevance=`) |
| embedding model or vector store | `keyword_only` | keyword search, reranked |
| keyword store | `vector_only` | vector search, reranked |
| any two, or both stores | `unavailable` | nothing: `RetrievalUnavailableError`, which `RetrieverTool` returns as a "retrieval is temporarily unavailable" result that doesn't count as evidence |

The mode is recorded as the `retrieval.mode` attribute on the
`rag.hybrid_retrieve` span and as the
`juris_ai_retrieval_searches_total{mode}` metric.

The query-embedding cache (the backend's, Redis by default) fails open
(`servers/backend/src/adapters/cache/fail_open.py`): with Redis unreachable or slower than
1 s, embeddings are computed instead, so retrieval stays `full`; each
failure is a warning and counts in `juris_ai_cache_unavailable_total`, and
Redis is skipped for 30 s after one (review R23).

With the embedding model down, the answer gate can't score relevance either
(it uses the same model), so a chat turn still ends with the "couldn't
verify" answer, not an error (the backend's `agentic/evaluation/README.md`).

Golden-dataset retrieval in each mode (29 cases, top 5, 2026-09-30;
`evaluate_rag_retrieval.py --mode <mode>`):

| Mode | Pass rate | recall@5 | precision@5 | MRR |
|---|---|---|---|---|
| `full` | 75.86% (22) | 0.7586 | 0.1517 | 0.6017 |
| `keyword_only` (embeddings down) | 75.86% (22) | 0.7586 | 0.1586 | 0.5718 |
| `no_rerank` (reranker down) | 68.97% (20) | 0.6897 | 0.1379 | 0.5345 |

## Evaluation

```mermaid
sequenceDiagram
    participant Script as evaluate_rag_retrieval.py
    participant Loader as GoldenDatasetLoader
    participant Runner as RetrievalEvaluationRunner
    participant Retriever as ModeCheckedRetriever<br/>(HybridRetriever)
    participant Metrics as RecallAtK / PrecisionAtK / MRR / FaithfulnessMetric
    participant FB as FaithfulnessBackend
    participant Judge as LLM judge (Groq/local)

    Script->>Loader: load(legal_retrieval_gold_v1.json)
    Loader-->>Script: GoldenDataset (29 cases)
    Script->>Runner: evaluate(dataset)
    loop each case
        Runner->>Retriever: retrieve(query, top_k=5)
        Retriever-->>Runner: RetrievalResult[]<br/>(or RetrievalModeError: stop, exit 2)
        Runner->>Metrics: evaluate(case, results)
        Metrics->>FB: evaluate(query, answer, contexts)
        Note over FB,Judge: only called if the case has a<br/>generated `answer` -- today's golden<br/>dataset has none, so this is a no-op<br/>("not applicable", passed=True) for<br/>every case (see script comment)
        FB->>Judge: generate(prompt) [temperature=0.0]
        Judge-->>FB: score
        FB-->>Metrics: faithfulness score
        Metrics-->>Runner: MetricResult[]
    end
    Runner-->>Script: RetrievalEvaluationReport
```

Run it from `servers/backend/` (the script is a backend composition root):
`PYTHONPATH=src poetry run python scripts/python/evaluate_rag_retrieval.py
[--mode full|keyword_only|no_rerank] [--min-pass-rate 65] [--summary FILE]`,
or `make rag-eval RAG_EVAL_MODE=<mode>` from the repository root.

- `--mode` (default `full`) is the retrieval mode every query must run
  in. The eval wraps the retriever's components
  (`evaluation/retrieval_mode.py`, `ModeCheckedRetriever`) and stops at
  the first query that runs in another mode, printing the underlying
  error (exit 2). So an unreachable embedding model fails the run
  instead of silently measuring keyword-only search. (The Redis cache
  in front of it fails open: with Redis down, embeddings are computed.) `keyword_only` and `no_rerank` disable
  the embedding model or the reranker on purpose.
- `--min-pass-rate` fails the run (exit 1) below that pass rate.
- `--summary` appends a Markdown table (mode used, pass rate, mean
  scores, search latency p50/p95, pass rate by style) to a file, e.g.
  `$GITHUB_STEP_SUMMARY`.
- `--dataset` picks the golden set: `legal_retrieval_gold_v2.json` (the
  default, which CI gates on) or `legal_retrieval_gold_v1.json` (29 cases,
  kept for history). v2 has 60 cases: every
  v1 query, 31 more, and a `style` per case, `statutory` or `paraphrase`
  (a plain-language question that shares little wording with the
  provision). v2 also quotes the indexed text for 7 v1 cases whose
  expected evidence occurs in no chunk (curly quotes, PDF spacing
  artifacts), which v1 can never pass: 22/29 (75.86%) is v1's ceiling.

#### Retrieval value check (2026-10-01)

Each mode on both golden sets, top 5, CPU host (search latency includes
the reranker; v1 latencies were measured with other work running):

| Mode | v1 | v2 | v2 statutory | v2 paraphrase | v2 MRR | Search p50 / p95 |
|---|---|---|---|---|---|---|
| `full` | 75.86% | 91.67% | 92.9% (39/42) | 88.9% (16/18) | 0.688 | 8.4 s / 15.3 s |
| `keyword_only` | 75.86% | 93.33% | 97.6% (41/42) | 83.3% (15/18) | 0.686 | 7.0 s / 8.8 s |
| `no_rerank` | 68.97% | 86.67% | 88.1% (37/42) | 83.3% (15/18) | 0.624 | 12 ms / 16 ms |

The reranker adds about 5 points and 0.06 MRR, and is nearly all of the
search time on a CPU. Embeddings help plain-language questions (one more
of 18) and cost two statutory ones, so on this corpus they don't clearly
pay for themselves; a larger paraphrase set would settle it.

CI (`.github/workflows/rag-eval.yaml`, daily and on demand) runs all
three modes on golden set v2 with Postgres and Redis services and the same
models as dev (cached between runs), and gates each one: `full` and
`keyword_only` at a pass rate of 85% and MRR 0.60, `no_rerank` at 80% and
0.55 (about four cases below what each scored, see "Retrieval value
check"). `--min-mrr` uses `RetrievalQualityGate`
(`evaluation/models/quality_gate.py`): the pass rate only checks that the
evidence is in the top 5, so a ranking regression needs its own floor.
All three appear in the job summary.
Other entry points (in `servers/backend/`): `scripts/python/compare_rag_retrieval.py` (compare two
configurations), `scripts/python/evaluate_rag_retrieval_comparison.py`.

**Live result, captured 2026-09-13** against the indexed IT Act 2000
corpus (170 chunks): **22/29 cases passed (75.86% pass rate)**,
`recall@5=0.759`, `precision@5=0.152`, `mrr=0.602`. `faithfulness=0.0`
is expected, not a failure — see the note above. 7 failing cases share
one pattern: `recall@5`/`precision@5`/`mrr` all `0.0` (expected
evidence never retrieved in the top 5) — worth a closer look before
trusting retrieval quality on those queries specifically.

### Faithfulness

`FaithfulnessMetric` asks an injected `FaithfulnessBackend`
(`rag_pipeline.evaluation`) for the score. The judges themselves — the
hand-rolled `RAGEvaluator.faithfulness()` and the ragas-backed one,
selected by `settings.llm.faithfulness_backend` — are answer judging, which
the backend's answer gate uses in both RAG modes, so they live in the
backend: `servers/backend/src/agentic/evaluation/judging/`, built by
`wiring/factories/evaluation.py::build_faithfulness_backend()`.

## Error handling

RAG components raise from the package's own hierarchy,
`rag_pipeline.errors` (the backend translates it into its
`core/exceptions/rag.py` errors in `wiring/rag_errors.py`). Unexpected
failures are logged with a stack trace and wrapped, preserving the
original as `__cause__`. Never log
document secrets, credentials, tokens, or sensitive document snippets
— prefer operational metadata (`source_id`, chunk count, `top_k`,
model name, candidate count).

---

Known architecture and security gaps are tracked privately by the maintainers.
