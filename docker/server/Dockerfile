# Build context: the repo root (docker/server/docker-compose.yml,
# publish-image.yaml), so both the backend (services/juris-api) and the
# packages it depends on (path dependencies, ../../packages/rag and
# ../../packages/authz) are reachable. The backend stays at /juris_api; the
# packages go to /packages, so the path dependencies resolve the same way as
# in the repo.
# Dockerfile.dockerignore (next to this file) limits the context to what
# the image copies.

# ==============================================================================
# Stage 1: Build Stage (Builder)
# ==============================================================================
FROM python:3.11-slim AS builder

# Pinned so rebuilds (and the image vulnerability scan) are
# reproducible. >=2.3.3 for CVE-2026-34591; 2.5 also allows dulwich 1.x
# (0.25.x carries three HIGH CVEs).
ARG POETRY_VERSION=2.5.1

# Set WORKDIR to /juris_api so virtualenv paths match the runtime container
WORKDIR /juris_api

# No pip in the project venv: Poetry installs without it, nothing at
# runtime uses it, and pip's vendored msgpack/pkg_resources are flagged
# by the image scan with no fixed pip release yet.
ENV POETRY_VIRTUALENVS_IN_PROJECT=true \
    POETRY_VIRTUALENVS_OPTIONS_NO_PIP=true

RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    && rm -rf /var/lib/apt/lists/*

# Upgrade the base image's own pip/setuptools/wheel first: the copies
# python:3.11-slim ships (setuptools 70.x, vendoring jaraco.context 5.3
# and wheel 0.45) carry fixable HIGH CVEs that the image scan flags.
RUN pip install --no-cache-dir --upgrade pip setuptools wheel \
    && pip install --no-cache-dir "poetry==${POETRY_VERSION}"

COPY services/juris-api/pyproject.toml services/juris-api/poetry.lock* ./
COPY packages/rag/pyproject.toml packages/rag/poetry.lock* /packages/rag/
COPY packages/authz/pyproject.toml packages/authz/poetry.lock* /packages/authz/
COPY packages/crypto/pyproject.toml packages/crypto/poetry.lock* /packages/crypto/

# Install dependencies.
# PyTorch is configured in pyproject.toml to use the CPU-only repository,
# avoiding CUDA/NVIDIA packages in the CPU-based application image.
# --no-directory: every third-party dependency (juris_rag's included),
# but not the packages themselves, so a change to their source (or
# README) does not invalidate this (~2 GB) layer.
# --without dev: test, lint and AWS tooling never runs in the container, and
# its CVEs would fail the image scan. The eval group stays: ragas is a
# runtime option (faithfulness_backend, config/llm.py).
RUN poetry install --no-interaction --no-ansi --no-root --no-directory --without dev

# Then the packages, as the lock says: editable installs pointing at
# /packages/*/src (the runtime stage keeps the same paths; the dev compose
# file bind-mounts them for --reload).
COPY packages/rag/README.md /packages/rag/
COPY packages/rag/src /packages/rag/src
COPY packages/authz/README.md /packages/authz/
COPY packages/crypto/README.md /packages/crypto/
COPY packages/authz/src /packages/authz/src
COPY packages/crypto/src /packages/crypto/src
RUN poetry install --no-interaction --no-ansi --no-root --without dev


# ==============================================================================
# Stage 2: Final Runtime Stage
# ==============================================================================
FROM python:3.11-slim AS runtime

# Apply Debian security updates the base tag doesn't carry yet (it can lag
# trixie-security by days; e.g. openssl deb13u3). In the final stage so the
# shipped image is patched; the publish workflow rebuilds this stage without
# cache so the upgrade actually re-runs.
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

ARG POETRY_VERSION=2.5.1

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/juris_api/src \
    PATH="/juris_api/.venv/bin:$PATH" \
    POETRY_VIRTUALENVS_IN_PROJECT=true

WORKDIR /juris_api

RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Upgrade the base image's own pip/setuptools/wheel first: the copies
# python:3.11-slim ships (setuptools 70.x, vendoring jaraco.context 5.3
# and wheel 0.45) carry fixable HIGH CVEs that the image scan flags.
RUN pip install --no-cache-dir --upgrade pip setuptools wheel \
    && pip install --no-cache-dir "poetry==${POETRY_VERSION}" \
    && python -m pip uninstall --yes pip

# Create non-root user and runtime directories
RUN useradd -m -u 1000 appuser \
    && mkdir -p \
    data/raw \
    data/db \
    data/vector_db \
    data/cache \
    logs \
    && chown -R appuser:appuser /juris_api

# Copy virtual environment from builder.
COPY --from=builder \
    --chown=appuser:appuser \
    /juris_api/.venv \
    /juris_api/.venv

# The token counter's encoding (cl100k_base), fetched now so it ships in
# the image: tiktoken otherwise downloads it on the first count, inside a
# chat turn and on the event loop, and a recreated container had no copy
# (on 2026-12-07 a failed DNS lookup for it ended a turn with a 500).
ENV TIKTOKEN_CACHE_DIR=/juris_api/.cache/tiktoken
RUN mkdir -p "$TIKTOKEN_CACHE_DIR" \
    && /juris_api/.venv/bin/python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')" \
    && chown -R appuser:appuser /juris_api/.cache

# Copy project definition files.
COPY --chown=appuser:appuser services/juris-api/pyproject.toml services/juris-api/poetry.lock* ./

# Copy application configuration.
COPY --chown=appuser:appuser services/juris-api/alembic.ini ./alembic.ini

# Copy source code.
COPY --chown=appuser:appuser services/juris-api/src ./src

# The packages (installed editable from these paths in the builder stage).
COPY --chown=appuser:appuser packages/rag/pyproject.toml packages/rag/README.md /packages/rag/
COPY --chown=appuser:appuser packages/rag/src /packages/rag/src
COPY --chown=appuser:appuser packages/authz/pyproject.toml packages/authz/README.md /packages/authz/
COPY --chown=appuser:appuser packages/crypto/pyproject.toml packages/crypto/README.md /packages/crypto/
COPY --chown=appuser:appuser packages/authz/src /packages/authz/src
COPY --chown=appuser:appuser packages/crypto/src /packages/crypto/src

# The exact build: publish-image.yaml passes X.Y.Z-rc.N (or
# develop-<sha7>), which /health, OpenAPI and OTel report. A promoted
# release keeps it: the image isn't rebuilt, and its pyproject.toml still
# holds the previous release. Empty for local builds, which then report the
# pyproject version (config/version.py). Last, so changing it rebuilds no
# layer above.
ARG APP_VERSION=""
ENV APP_VERSION=${APP_VERSION}

USER appuser

EXPOSE 8000

HEALTHCHECK \
    --interval=30s \
    --timeout=10s \
    --start-period=15s \
    --retries=3 \
    CMD python -c \
    "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/v1/health', timeout=5)"

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
