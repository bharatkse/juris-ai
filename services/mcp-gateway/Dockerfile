# MCP gateway image. Build context: the repo root
# (docker/mcp-gateway/docker-compose.yml), for the access policy package it
# depends on (packages/authz, packages/crypto). Paths match the repo's, so that the path
# dependency resolves. It holds no secret: upstream
# addresses and the JWKS URL come from the environment, the audit's keys from
# secret files, and the token signing key stays with juris-api.
FROM python:3.11-slim AS builder

ARG POETRY_VERSION=2.5.1
ENV POETRY_VIRTUALENVS_IN_PROJECT=true \
    POETRY_VIRTUALENVS_OPTIONS_NO_PIP=true

WORKDIR /services/mcp-gateway

RUN pip install --no-cache-dir --upgrade pip setuptools wheel \
    && pip install --no-cache-dir "poetry==${POETRY_VERSION}"

COPY services/mcp-gateway/pyproject.toml services/mcp-gateway/poetry.lock ./
COPY packages/authz/pyproject.toml packages/authz/README.md /packages/authz/
COPY packages/authz/src /packages/authz/src
COPY packages/crypto/pyproject.toml packages/crypto/README.md /packages/crypto/
COPY packages/crypto/src /packages/crypto/src
RUN poetry install --only main --no-root --no-interaction --no-ansi


FROM python:3.11-slim AS runtime

RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall --yes setuptools wheel pip

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/services/mcp-gateway/src \
    PATH="/services/mcp-gateway/.venv/bin:$PATH"

WORKDIR /services/mcp-gateway

RUN useradd --no-create-home --uid 1000 gateway

COPY --from=builder /services/mcp-gateway/.venv ./.venv
# Installed editable from this path in the builder stage.
COPY packages/authz/src /packages/authz/src
COPY packages/crypto/src /packages/crypto/src
COPY services/mcp-gateway/alembic.ini ./
COPY services/mcp-gateway/src ./src

# The audit's outbox. A volume mounted here gets this owner.
RUN install --directory --owner=gateway --group=gateway --mode=700 /var/lib/mcp-gateway/outbox

USER gateway

EXPOSE 8010

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8010/health', timeout=4)"]

# --no-access-log: the gateway logs each call itself, with its verdict.
CMD ["uvicorn", "--factory", "mcp_gateway.main:app", "--host", "0.0.0.0", "--port", "8010", "--no-access-log"]
