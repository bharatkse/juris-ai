# Build context: servers/ (docker/server/docker-compose.yml,
# publish-image.yaml), so both the backend and the rag_pipeline package it
# depends on (a path dependency, ../rag_pipeline) are reachable. The backend
# stays at /juris_ai_server; rag_pipeline goes to /rag_pipeline, its
# sibling, so the path dependency resolves the same way as in the repo.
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

# Set WORKDIR to /juris_ai_server so virtualenv paths match the runtime container
WORKDIR /juris_ai_server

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

COPY backend/pyproject.toml backend/poetry.lock* ./
COPY rag_pipeline/pyproject.toml rag_pipeline/poetry.lock* /rag_pipeline/

# Install dependencies.
# PyTorch is configured in pyproject.toml to use the CPU-only repository,
# avoiding CUDA/NVIDIA packages in the CPU-based application image.
# --no-directory: every third-party dependency (rag_pipeline's included),
# but not the rag_pipeline package itself, so a change to its source (or
# README) does not invalidate this (~2 GB) layer.
RUN poetry install --no-interaction --no-ansi --no-root --no-directory

# Then rag_pipeline itself, as the lock says: an editable install pointing
# at /rag_pipeline/src (the runtime stage keeps the same path; the dev
# compose file bind-mounts it for --reload).
COPY rag_pipeline/README.md /rag_pipeline/
COPY rag_pipeline/src /rag_pipeline/src
RUN poetry install --no-interaction --no-ansi --no-root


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
    PYTHONPATH=/juris_ai_server/src \
    PATH="/juris_ai_server/.venv/bin:$PATH" \
    POETRY_VIRTUALENVS_IN_PROJECT=true

WORKDIR /juris_ai_server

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
    && chown -R appuser:appuser /juris_ai_server

# Copy virtual environment from builder.
COPY --from=builder \
    --chown=appuser:appuser \
    /juris_ai_server/.venv \
    /juris_ai_server/.venv

# Copy project definition files.
COPY --chown=appuser:appuser backend/pyproject.toml backend/poetry.lock* ./

# Copy application configuration.
COPY --chown=appuser:appuser backend/alembic.ini ./alembic.ini

# Copy source code.
COPY --chown=appuser:appuser backend/src ./src

# The rag_pipeline package (installed editable from this path in the
# builder stage).
COPY --chown=appuser:appuser rag_pipeline/pyproject.toml rag_pipeline/README.md /rag_pipeline/
COPY --chown=appuser:appuser rag_pipeline/src /rag_pipeline/src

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
