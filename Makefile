# ============================================================================
# Juris AI - Local Development Makefile
#
# Lives at the repo root, next to ./setup.sh, because it drives paths outside
# services/juris-api/ (docker/, iac/). Run `make` from the repo root. Python-side tooling
# (poetry, alembic, pytest, ruff, sam, services/juris-api/scripts) runs inside services/juris-api/ via
# the IN_SERVER prefix below.
#
# Purpose:
#   - Manage local development using Floci, Docker, SAM, and Poetry
#   - Provide developer-friendly commands for setup, testing, deployment
#   - Keep workflows CI-friendly and reproducible
#
# Philosophy:
#   - Makefile is the entry point for build/test/quality/migrations/IaC
#   - Stack lifecycle (install/start/stop/reinstall/cleanup/uninstall of the
#     server, dependencies, observability and development stacks) is owned by
#     ./setup.sh -- this Makefile only builds, tests, migrates, deploys and
#     inspects the running stack
#   - Size/split policy: see CONTRIBUTING.md ("Splitting large scripts")
#   - Intent-based commands instead of raw CLI usage
#   - Safe defaults with override-friendly variables
#   - Auto-detects dev vs snd based on Floci health
#   - Every Docker stack is its own Compose project; the project name is the
#     top-level `name:` in each docker/**/docker-compose*.yml
# ============================================================================

SHELL := /bin/bash
.DEFAULT_GOAL := help

# ============================================================================
# Colors
# ============================================================================
GREEN  := $(shell tput -Txterm setaf 2)
YELLOW := $(shell tput -Txterm setaf 3)
WHITE  := $(shell tput -Txterm setaf 7)
CYAN   := $(shell tput -Txterm setaf 6)
RED    := $(shell tput -Txterm setaf 1)
BOLD   := $(shell tput bold)
RESET  := $(shell tput -Txterm sgr0)

# -------------------------------------------------
# Project
# -------------------------------------------------

PROJECT_ROOT := $(CURDIR)
SERVER_DIR   := $(PROJECT_ROOT)/services/juris-api
RAG_DIR      := $(PROJECT_ROOT)/packages/rag
GATEWAY_DIR  := $(PROJECT_ROOT)/services/mcp-gateway

# Prefix for every recipe line that must run with services/juris-api/ as its working
# directory (poetry, alembic, pytest, ruff, mypy, sam, services/juris-api/scripts).
IN_SERVER := cd $(SERVER_DIR) &&

PYTHONPATH := $(SERVER_DIR)/src

export PYTHONPATH

# packages/rag: an installable package the backend depends on as a
# path dependency (services/juris-api/pyproject.toml), so it is already
# installed (editable) in the shared repo-root .venv. Its targets run that
# venv's tools directly, from packages/rag/, with ONLY the package's
# own src/ on PYTHONPATH: a test or type check that needed backend code
# fails here. Never `poetry install --sync` from packages/rag/
# against the shared venv: it would remove the backend's dependencies.
RAG_VENV_BIN := $(PROJECT_ROOT)/.venv/bin
IN_RAG       := cd $(RAG_DIR) && PYTHONPATH=$(RAG_DIR)/src

# services/mcp-gateway: its own project and lock, a subset of the backend's
# dependencies, so it also uses the shared venv's tools. Same rule: only its
# own src/ is importable, and never `poetry install --sync` from there.
IN_GATEWAY      := cd $(GATEWAY_DIR) && PYTHONPATH=$(GATEWAY_DIR)/src
# Gmail is set up once its client secret is there (docs/runbooks/connect-gmail.md).
GATEWAY_GMAIL := $(wildcard $(or $(MCP_GATEWAY_SECRETS_DIR),docker/mcp-gateway/secrets)/google_client_secret)
GATEWAY_COMPOSE := docker compose -f docker/mcp-gateway/docker-compose.yml \
	$(if $(GATEWAY_GMAIL),-f docker/mcp-gateway/docker-compose.gmail.yml)

# packages/authz: the access policy both services depend on (path dependency,
# installed editable in the shared venv). Same rule as packages/rag.
AUTHZ_DIR := $(PROJECT_ROOT)/packages/authz
IN_AUTHZ  := cd $(AUTHZ_DIR) && PYTHONPATH=$(AUTHZ_DIR)/src

# packages/crypto: encryption, keyed hashes and hash chains of the audit
# records (path dependency of both services). Same rule as packages/rag.
CRYPTO_DIR := $(PROJECT_ROOT)/packages/crypto
IN_CRYPTO  := cd $(CRYPTO_DIR) && PYTHONPATH=$(CRYPTO_DIR)/src

# ragas (imported transitively wherever agentic.evaluation.judging.faithfulness_backend
# is, regardless of which backend is selected) starts a background
# analytics thread + atexit network flush unless told not to -- this is
# ragas' own sanctioned opt-out (see ragas/_analytics.py). conftest.py
# sets this too (for non-Make pytest invocations); this covers every
# other target here (scripts/, etc.) that isn't routed through pytest.
RAGAS_DO_NOT_TRACK := true

export RAGAS_DO_NOT_TRACK


# ============================================================================
# Environment Detection
#
# Floci running  -> MODE=dev
# Floci not found -> MODE=snd
#
# Override:
#   make <target> MODE=dev
#   make <target> MODE=snd
# ============================================================================
FLOCI_HEALTH_URL := http://localhost:4566/_localstack/health

_FLOCI_UP := $(shell curl -sf --max-time 2 $(FLOCI_HEALTH_URL) > /dev/null 2>&1 && echo "yes" || echo "no")

ifndef MODE
  ifeq ($(_FLOCI_UP),yes)
    MODE := dev
  else
    MODE := snd
  endif
endif

# ============================================================================
# Terraform / IaC provider selection
#
# Only PROVIDER=aws has a real implementation today -- see
# iac/terraform/modules/*/gcp|azure/README.md for the not-yet-built
# contracts. Passing PROVIDER=gcp fails fast with a clear message via
# the provider_name variable's own validation block, not a Makefile
# guard, so the error is the same whether Terraform is invoked
# through make or directly.
# ============================================================================
PROVIDER ?= aws
TF_DIR   := iac/terraform

ifeq ($(MODE),dev)
  TFVARS := dev.floci.tfvars
else
  TFVARS := prod.$(PROVIDER).tfvars
endif

# ============================================================================
# Application / AWS Configuration
# ============================================================================
MAIN_STACK_NAME := juris-ai-service-main
ECS_STACK_NAME  := juris-ai-service-ecs

API_NAME := juris-ai-api-snd

AWS_REGION := us-east-1
ENDPOINT   := http://localhost:4566

MAIN_TEMPLATE  := iac/cloud/template.yaml
ECS_TEMPLATE   := iac/cloud/ecs-template.yaml
# Relative to services/juris-api/, where `sam build` / `sam deploy` run (see IN_SERVER).
BUILD_TEMPLATE := .aws-sam/build/template.yaml

POETRY  := poetry
ALEMBIC := alembic
# In its own pipx environment, not the project venv: aws-sam-cli pins
# click==8.1.8, which blocks security updates of runtime dependencies.
SAM     := pipx run --spec aws-sam-cli==1.166.2 sam

STACK_NAME :=
TEMPLATE  :=

STACK_DEPLOY := main

# ============================================================================
# Docker Configuration
# ============================================================================
# Project names come from `name:` in each compose file (single source of truth,
# shared with ./setup.sh); do not pass --project-name here.
DOCKER_COMPOSE := docker compose --env-file services/juris-api/.env

SERVER_COMPOSE        := $(DOCKER_COMPOSE) -f docker/server/docker-compose.yml
OBSERVABILITY_COMPOSE := $(DOCKER_COMPOSE) -f docker/observability/docker-compose.yml
OLLAMA_COMPOSE        := $(DOCKER_COMPOSE) -f docker/development/docker-compose-llm.yml
# Do not pass services/juris-api/.env here (DB secrets). Web env is compose defaults / WEB_PORT.
CLIENTS_COMPOSE       := docker compose -f docker/clients/docker-compose.yml
WEB_DIR               := $(PROJECT_ROOT)/clients/web
WEB_IMAGE             := juris-ai-web:local

# Compose service name (not container name) of the API.
API_SERVICE := api

TEST      ?=
S3_BUCKET ?= juris-ai-document-snd

# ============================================================================
# CloudFormation Template Selection
# ============================================================================
ifeq ($(STACK_DEPLOY),main)

  STACK_NAME := $(MAIN_STACK_NAME)-$(MODE)
  TEMPLATE   := $(MAIN_TEMPLATE)

else

  STACK_NAME := $(ECS_STACK_NAME)-$(MODE)
  TEMPLATE   := $(ECS_TEMPLATE)

endif

# ============================================================================
# AWS Environment
#
# dev:
#   Floci endpoint + dummy credentials
#
# snd:
#   Real AWS region
# ============================================================================
ifeq ($(MODE),dev)

  AWS_ENV := AWS_ACCESS_KEY_ID=test \
             AWS_SECRET_ACCESS_KEY=test \
             AWS_DEFAULT_REGION=$(AWS_REGION) \
             AWS_ENDPOINT_URL=$(ENDPOINT)

else

  AWS_ENV := AWS_DEFAULT_REGION=$(AWS_REGION)

endif

# ============================================================================
# Guards — prevent accidental cross-env ops
# ============================================================================

.PHONY: _require-dev

_require-dev:
	@if [ "$(MODE)" != "dev" ]; then \
	  echo "$(RED) This target requires MODE=dev$(RESET)"; \
	  exit 1; \
	fi; \
	if [ "$(_FLOCI_UP)" != "yes" ]; then \
	  echo "$(YELLOW)⚠ Floci is not running, but MODE=dev is forced$(RESET)"; \
	fi

.PHONY: _require-floci

# cf-deploy / iac-apply need Floci (not the API) when MODE=dev. This only
# checks -- Floci is started by ./setup.sh, never by this Makefile.
_require-floci:
	@if [ "$(MODE)" = "dev" ] && [ "$(_FLOCI_UP)" != "yes" ]; then \
	  echo "$(RED)Floci is not running. Start it with: ./setup.sh --install --dependency floci$(RESET)"; \
	  exit 1; \
	fi

.PHONY: _confirm-snd

_confirm-snd:
	@if [ "$(MODE)" = "snd" ]; then \
	  read -p "$(YELLOW)⚠  You are targeting the SND (real AWS) environment. Continue? [y/N] $(RESET)" and; \
	  [ "$$and" = "y" ] || exit 1; \
	fi

# ============================================================================
# API Gateway Auto-Discovery
# ============================================================================

define GET_API_ID
$(shell \
	$(AWS_ENV) aws apigateway get-rest-apis \
		--query "items[?name=='$(API_NAME)'].id | [0]" \
		--output text 2>/dev/null \
)
endef

define GET_API_KEY
$(shell \
	API_ID="$(call GET_API_ID)"; \
	USAGE_PLAN_ID=$$($(AWS_ENV) aws apigateway get-usage-plans \
		--query "items[?apiStages[?apiId=='$$API_ID']].id | [0]" \
		--output text 2>/dev/null); \
	API_KEY_ID=$$($(AWS_ENV) aws apigateway get-usage-plan-keys \
		--usage-plan-id $$USAGE_PLAN_ID \
		--query "items[0].id" \
		--output text 2>/dev/null); \
	$(AWS_ENV) aws apigateway get-api-key \
		--api-key $$API_KEY_ID \
		--include-value \
		--query "value" \
		--output text 2>/dev/null \
)
endef

API_ID  ?= $(call GET_API_ID)
API_KEY ?= $(call GET_API_KEY)

# ============================================================================
# Environment Information
# ============================================================================

.PHONY: env-info

env-info: ## Show active environment and resolved configuration
	@echo ''
	@echo '$(CYAN)$(BOLD)╔══════════════════════════════════════════════╗$(RESET)'
	@echo '$(CYAN)$(BOLD)║           Juris AI — Active Config           ║$(RESET)'
	@echo '$(CYAN)$(BOLD)╚══════════════════════════════════════════════╝$(RESET)'
	@echo ''

	@if [ "$(MODE)" = "dev" ]; then \
	  echo "  $(GREEN)ENV$(RESET)             dev  $(CYAN)(Floci — local)$(RESET)"; \
	else \
	  echo "  $(YELLOW)ENV$(RESET)             snd  $(RED)(real AWS — be careful)$(RESET)"; \
	fi

	@echo "  $(GREEN)MODE$(RESET)            $(MODE)"
	@echo "  $(GREEN)PROVIDER$(RESET)        $(PROVIDER)"
	@echo "  $(GREEN)REGION$(RESET)          $(AWS_REGION)"
	@echo "  $(GREEN)STACK$(RESET)           $(STACK_NAME)"
	@echo "  $(GREEN)TEMPLATE$(RESET)        $(TEMPLATE)"
	@echo "  $(GREEN)API_SERVICE$(RESET)     $(API_SERVICE)"
	@echo "  $(GREEN)S3_BUCKET$(RESET)       $(S3_BUCKET)"

	@if [ "$(MODE)" = "dev" ]; then \
	  echo "  $(GREEN)ENDPOINT$(RESET)        $(ENDPOINT)"; \
	fi

	@echo "  $(GREEN)Floci$(RESET)      $(_FLOCI_UP)"
	@echo ''
	@echo "  Override with: $(YELLOW)make <target> MODE=dev|snd$(RESET)"
	@echo ''

# ============================================================================
# Bootstrap
# ============================================================================

.PHONY: bootstrap

bootstrap:
	@chmod +x $(SERVER_DIR)/scripts/bash/bootstrap.sh
	@$(IN_SERVER) ./scripts/bash/bootstrap.sh

# ============================================================================
# Docker - Application
# ============================================================================

# Install/start/stop/reinstall of the API (and every other stack) is done by
# ./setup.sh, e.g. `./setup.sh --reinstall --bundle server`. The targets
# below only build, inspect, and attach to an already-running stack.
.PHONY: docker-build docker-app-logs docker-ps docker-exec-app

docker-build: ## Build application Docker images
	@$(SERVER_COMPOSE) build --no-cache

docker-app-logs: ## Follow application container logs
	@$(SERVER_COMPOSE) logs -f $(API_SERVICE)

docker-ps: ## Show application containers
	@$(SERVER_COMPOSE) ps

docker-exec-app: ## Open shell in application container
	@$(SERVER_COMPOSE) exec $(API_SERVICE) bash

# Feature profiles (services/juris-api/docs/configuration.md): bootstrap values for
# RAG_ENABLED, ROUTING_LLM_PROVIDER and the other runtime settings, from
# services/juris-api/profiles/<name>.profile added after services/juris-api/.env. Both targets
# recreate only the API container. Runtime changes go through the admin
# settings API and need no restart.
# Both build the image first (--build, from the layer cache, so a no-op when
# nothing changed): the dev container bind-mounts the source but runs from the
# image's WORKDIR, PYTHONPATH and venv, so an image built before a Dockerfile,
# dependency or layout change would otherwise keep running stale code.
PROFILE_DIR := services/juris-api/profiles

.PHONY: server-run server-run-profile

# The MCP gateway container (services/mcp-gateway/README.md).
.PHONY: gateway-run gateway-stop gateway-logs gateway-key \
        gateway-audit-setup gateway-audit-verify gateway-audit-check-keys \
        gateway-audit-rotate gateway-alembic-revision \
        gateway-connections-forget gateway-connections-forget-confirm gateway-connections-rotate \
        gateway-sends-status gateway-sends-block gateway-sends-allow

# The database is DB_NAME in services/juris-api/.env unless AUDIT_DB_NAME says
# another one. Needed once before the first gateway-run, and after an update
# that brings a new revision.
gateway-audit-setup: ## Create the gateway audit's keys, database roles and tables; keeps what exists [AUDIT_DB_NAME=<database>]
	@ENV_FILE=$(SERVER_DIR)/.env AUDIT_DB_NAME="$(AUDIT_DB_NAME)" $(GATEWAY_DIR)/scripts/setup_audit.sh

gateway-alembic-revision: ## Generate an audit revision from tables.py, against a throwaway Postgres [msg="..."]
	@$(IN_GATEWAY) $(RAG_VENV_BIN)/python tests/audit_database.py revision "$(msg)"

# The audit's commands, in a container of their own with the gateway's settings
# and outbox, whether the gateway runs or not.
GATEWAY_AUDIT := $(GATEWAY_COMPOSE) run --rm --no-deps mcp-gateway python -m mcp_gateway.audit

# The send switches without the API, audited like a change made in it. Values go
# through the environment, not the command line, so quotes in them survive.
GATEWAY_SENDS := $(GATEWAY_COMPOSE) run --rm --no-deps mcp-gateway python -m mcp_gateway.sends
gateway-sends-block gateway-sends-allow: export SENDS_REASON = $(value REASON)
gateway-sends-block gateway-sends-allow: export SENDS_BY = $(or $(value BY),$(shell id -un))
gateway-sends-block gateway-sends-allow: export SENDS_SERVER = $(value SERVER)
gateway-sends-block gateway-sends-allow: export SENDS_TOOL = $(value TOOL)
SENDS_CHANGE = --reason "$$SENDS_REASON" --by "$$SENDS_BY" \
	$${SENDS_SERVER:+--server "$$SENDS_SERVER"} $${SENDS_TOOL:+--tool "$$SENDS_TOOL"}

gateway-sends-status: ## Show the gateway's send switches and the sends still running
	@$(GATEWAY_SENDS) status

gateway-sends-block: ## Stop all sends, a server's or a tool's, without the API [REASON=... BY=... SERVER=... TOOL=...]
	@$(GATEWAY_SENDS) block $(SENDS_CHANGE)

gateway-sends-allow: ## Let them out again [REASON=... BY=... SERVER=... TOOL=...]
	@$(GATEWAY_SENDS) allow $(SENDS_CHANGE)

gateway-audit-verify: ## Check the gateway audit's chain; lists calls without an outcome [HEAD=<sequence>:<mac>]
	@$(GATEWAY_AUDIT) verify $(if $(HEAD),--expect-head $(HEAD))

gateway-audit-check-keys: ## Check that the loaded keys open every audit record and Gmail connection (after a restore)
	@$(GATEWAY_AUDIT) check-keys
	$(if $(GATEWAY_GMAIL),@$(GATEWAY_CONNECTIONS) check-keys)

gateway-audit-rotate: ## Move stored audit records to the first content and index key; run after changing one and restarting
	@$(GATEWAY_AUDIT) rotate

# The users' Gmail connections. Forgetting them needs no key.
GATEWAY_CONNECTIONS := $(GATEWAY_COMPOSE) run --rm --no-deps mcp-gateway python -m mcp_gateway.google

gateway-connections-forget: ## Show how many Gmail connections a restored backup holds; changes nothing
	@$(GATEWAY_CONNECTIONS) forget-all

gateway-connections-forget-confirm: ## Delete all of them (after a restore); users connect again
	@$(GATEWAY_CONNECTIONS) forget-all --confirm

gateway-connections-rotate: ## Move the connections to the first connection key; run after changing it and restarting
	@$(GATEWAY_CONNECTIONS) rotate-keys

gateway-run: ## Build and start the MCP gateway (127.0.0.1:8010)
	@$(GATEWAY_COMPOSE) up -d --build

gateway-stop: ## Stop the MCP gateway
	@$(GATEWAY_COMPOSE) down

gateway-logs: ## Follow the MCP gateway's log
	@$(GATEWAY_COMPOSE) logs -f --tail=100

gateway-key: ## Print a new MCP_GATEWAY_SIGNING_KEY line for services/juris-api/.env (a secret)
	@openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 \
		| awk 'BEGIN { printf "MCP_GATEWAY_SIGNING_KEY=" } { printf "%s\\n", $$0 } END { print "" }'

server-run: ## (Re)build if needed and (re)start the API with services/juris-api/.env only
	@$(SERVER_COMPOSE) up -d --build --force-recreate --no-deps $(API_SERVICE)

server-run-profile: ## (Re)start the API with a feature profile [PROFILE=<name> in services/juris-api/profiles/]
ifndef PROFILE
	$(error Usage: make server-run-profile PROFILE=<name> (one of: $(notdir $(basename $(wildcard $(PROFILE_DIR)/*.profile)))))
endif
	@test -f $(PROFILE_DIR)/$(PROFILE).profile || { echo "No profile $(PROFILE_DIR)/$(PROFILE).profile"; exit 1; }
	@SERVER_PROFILE_FILE=$(PROJECT_ROOT)/$(PROFILE_DIR)/$(PROFILE).profile \
		$(SERVER_COMPOSE) -f docker/server/docker-compose.profile.yml up -d --build --force-recreate --no-deps $(API_SERVICE)
	@echo "API started with profile $(PROFILE): $$(grep -v '^#' $(PROFILE_DIR)/$(PROFILE).profile | xargs)"

# ============================================================================
# Docker - Observability Infrastructure
#
# Services:
#   - OpenTelemetry Collector
#   - Prometheus
#   - Grafana
#
# These services belong to the same Compose project but have
# an independent lifecycle, owned by ./setup.sh.
# ============================================================================

# Install/reinstall/cleanup/uninstall: ./setup.sh --install|--reinstall|--cleanup|--uninstall --bundle observability
.PHONY: infra-logs infra-ps

infra-logs: ## Follow observability infrastructure logs
	@$(OBSERVABILITY_COMPOSE) logs -f


infra-ps: ## Show observability infrastructure containers
	@$(OBSERVABILITY_COMPOSE) ps



# ============================================================================
# Docker - LLM Infrastructure
#
# Services:
#   - Ollama
#
# Ollama provides local LLM inference for Juris-AI.
# The LLM infrastructure has an independent lifecycle from the application,
# owned by ./setup.sh.
# ============================================================================

# Start/stop/reinstall: ./setup.sh --install|--reinstall --bundle development
# (starts Ollama and SearXNG). setup.sh does NOT pull the model -- run
# `make llm-pull` after it (also part of `make dev` / `make restart-hard`).
.PHONY: llm-pull llm-logs llm-ps llm-models-sync

llm-pull: ## Pull the configured local LLM model into Ollama (idempotent, skips if already present)
	@$(IN_SERVER) scripts/bash/pull_ollama_models.sh


llm-models-sync: ## Fetch each provider's model list and check its new models now (the API also does at startup)
	@$(IN_SERVER) DB_HOST=$(TEST_SERVICES_HOST) REDIS_HOST=$(TEST_SERVICES_HOST) LLM_LOCAL_BASE_URL=http://$(TEST_SERVICES_HOST):11434 PYTHONPATH=src $(POETRY) run python -m wiring.cli.sync_llm_models


llm-logs: ## Follow Ollama LLM infrastructure logs
	@$(OLLAMA_COMPOSE) logs -f


llm-ps: ## Show Ollama LLM infrastructure container
	@$(OLLAMA_COMPOSE) ps



# ============================================================================
# Poetry / Python
# ============================================================================

.PHONY: venv poetry-install poetry-update poetry-lock \
        poetry-check poetry-show poetry-activate

# The venv lives at the repo root; services/juris-api/.venv is a symlink so Poetry
# (in-project = true) installs into it. Created from services/juris-api/ so pyenv's
# services/juris-api/.python-version picks the interpreter.
venv: ## Create repo-root .venv and link services/juris-api/.venv to it
	@if [ -d $(SERVER_DIR)/.venv ] && [ ! -L $(SERVER_DIR)/.venv ]; then \
		echo "services/juris-api/.venv is a real directory; move it aside to use the root .venv"; \
		exit 1; \
	fi
	@test -d $(PROJECT_ROOT)/.venv || $(IN_SERVER) python3 -m venv ../../.venv
	@ln -sfn ../../.venv $(SERVER_DIR)/.venv

poetry-install: venv ## Install Python dependencies via Poetry
	@$(IN_SERVER) $(POETRY) install

poetry-update: ## Update Python dependencies via Poetry
	@$(IN_SERVER) $(POETRY) update

poetry-lock: ## Regenerate poetry.lock
	@$(IN_SERVER) $(POETRY) lock

poetry-check: ## Validate pyproject.toml
	@$(IN_SERVER) $(POETRY) check

poetry-show: ## Show dependency tree
	@$(IN_SERVER) $(POETRY) show --tree

poetry-activate: ## Activate Poetry virtual environment
	@$(IN_SERVER) VENV="$$(poetry env info --path)"; \
	echo "Activating $$VENV"; \
	exec bash --rcfile <(echo "source $$VENV/bin/activate")

# ============================================================================
# Code Quality
# ============================================================================

.PHONY: lint lint-imports format type-check ci pre-commit install-hooks \
        rag-lint rag-lint-imports rag-type-check \
        gateway-lint gateway-lint-imports gateway-type-check \
        authz-lint authz-lint-imports authz-type-check \
        crypto-lint crypto-lint-imports crypto-type-check

lint: rag-lint gateway-lint authz-lint crypto-lint ## Run Ruff linter (backend, juris_rag, mcp-gateway, juris_authz and juris_crypto)
	@echo '$(CYAN)Running linter...$(RESET)'
	@$(IN_SERVER) $(POETRY) run ruff check .
	@echo '$(GREEN)Linting passed$(RESET)'

rag-lint: ## Run Ruff linter on packages/rag
	@echo '$(CYAN)Running linter (juris_rag)...$(RESET)'
	@$(IN_RAG) $(RAG_VENV_BIN)/ruff check .
	@echo '$(GREEN)Linting passed (juris_rag)$(RESET)'

gateway-lint: ## Run Ruff linter on services/mcp-gateway
	@echo '$(CYAN)Running linter (mcp-gateway)...$(RESET)'
	@$(IN_GATEWAY) $(RAG_VENV_BIN)/ruff check .
	@echo '$(GREEN)Linting passed (mcp-gateway)$(RESET)'

authz-lint: ## Run Ruff linter on packages/authz
	@echo '$(CYAN)Running linter (juris_authz)...$(RESET)'
	@$(IN_AUTHZ) $(RAG_VENV_BIN)/ruff check .
	@echo '$(GREEN)Linting passed (juris_authz)$(RESET)'

crypto-lint: ## Run Ruff linter on packages/crypto
	@echo '$(CYAN)Running linter (juris_crypto)...$(RESET)'
	@$(IN_CRYPTO) $(RAG_VENV_BIN)/ruff check .
	@echo '$(GREEN)Linting passed (juris_crypto)$(RESET)'

format: ## Format code and run pre-commit hooks
	@echo '$(CYAN)Running auto-formatters...$(RESET)'
	@$(IN_SERVER) $(POETRY) run ruff check . --fix
	@$(IN_SERVER) $(POETRY) run ruff format .
	@$(IN_RAG) $(RAG_VENV_BIN)/ruff check . --fix
	@$(IN_RAG) $(RAG_VENV_BIN)/ruff format .
	@$(IN_GATEWAY) $(RAG_VENV_BIN)/ruff check . --fix
	@$(IN_GATEWAY) $(RAG_VENV_BIN)/ruff format .
	@$(IN_AUTHZ) $(RAG_VENV_BIN)/ruff check . --fix
	@$(IN_AUTHZ) $(RAG_VENV_BIN)/ruff format .
	@$(IN_CRYPTO) $(RAG_VENV_BIN)/ruff check . --fix
	@$(IN_CRYPTO) $(RAG_VENV_BIN)/ruff format .
	@$(IN_SERVER) $(POETRY) run pre-commit run -c $(PROJECT_ROOT)/.pre-commit-config.yaml --all-files
	@echo '$(GREEN)Auto-formatting complete$(RESET)'

lint-imports: rag-lint-imports gateway-lint-imports authz-lint-imports crypto-lint-imports ## Check layer-boundary import contracts (import-linter, all packages)
	@echo '$(CYAN)Checking import contracts...$(RESET)'
	@$(IN_SERVER) $(POETRY) run lint-imports
	@echo '$(GREEN)Import contracts kept$(RESET)'

rag-lint-imports: ## Check that packages/rag imports nothing from the backend
	@echo '$(CYAN)Checking import contracts (juris_rag)...$(RESET)'
	@$(IN_RAG) $(RAG_VENV_BIN)/lint-imports
	@echo '$(GREEN)Import contracts kept (juris_rag)$(RESET)'

gateway-lint-imports: ## Check mcp-gateway's layers and that it imports nothing from the backend
	@echo '$(CYAN)Checking import contracts (mcp-gateway)...$(RESET)'
	@$(IN_GATEWAY) $(RAG_VENV_BIN)/lint-imports
	@echo '$(GREEN)Import contracts kept (mcp-gateway)$(RESET)'

authz-lint-imports: ## Check that packages/authz imports neither service
	@echo '$(CYAN)Checking import contracts (juris_authz)...$(RESET)'
	@$(IN_AUTHZ) $(RAG_VENV_BIN)/lint-imports
	@echo '$(GREEN)Import contracts kept (juris_authz)$(RESET)'

crypto-lint-imports: ## Check that packages/crypto imports neither service
	@echo '$(CYAN)Checking import contracts (juris_crypto)...$(RESET)'
	@$(IN_CRYPTO) $(RAG_VENV_BIN)/lint-imports
	@echo '$(GREEN)Import contracts kept (juris_crypto)$(RESET)'

type-check: rag-type-check gateway-type-check authz-type-check crypto-type-check ## Run mypy type checker (backend, juris_rag, mcp-gateway, juris_authz and juris_crypto)
	@echo '$(CYAN)Running type checks...$(RESET)'
	@$(IN_SERVER) $(POETRY) run mypy src/ scripts/
	@echo '$(GREEN)Type checking passed$(RESET)'

rag-type-check: ## Run mypy on packages/rag
	@echo '$(CYAN)Running type checks (juris_rag)...$(RESET)'
	@$(IN_RAG) $(RAG_VENV_BIN)/mypy src/
	@echo '$(GREEN)Type checking passed (juris_rag)$(RESET)'

gateway-type-check: ## Run mypy on services/mcp-gateway
	@echo '$(CYAN)Running type checks (mcp-gateway)...$(RESET)'
	@$(IN_GATEWAY) $(RAG_VENV_BIN)/mypy src/ tests/
	@echo '$(GREEN)Type checking passed (mcp-gateway)$(RESET)'

authz-type-check: ## Run mypy on packages/authz
	@echo '$(CYAN)Running type checks (juris_authz)...$(RESET)'
	@$(IN_AUTHZ) $(RAG_VENV_BIN)/mypy src/ tests/
	@echo '$(GREEN)Type checking passed (juris_authz)$(RESET)'

crypto-type-check: ## Run mypy on packages/crypto
	@echo '$(CYAN)Running type checks (juris_crypto)...$(RESET)'
	@$(IN_CRYPTO) $(RAG_VENV_BIN)/mypy src/ tests/
	@echo '$(GREEN)Type checking passed (juris_crypto)$(RESET)'

ci: ## Run lint, import contracts, type-check, and tests
	@echo '$(CYAN)Running CI pipeline...$(RESET)'
	@$(MAKE) lint
	@$(MAKE) lint-imports
	@$(MAKE) type-check
	@$(MAKE) test
	@echo '$(GREEN)CI pipeline passed$(RESET)'

pre-commit: ## Run pre-commit hooks
	@echo '$(CYAN)Running pre-commit hooks...$(RESET)'
	@$(IN_SERVER) $(POETRY) run pre-commit run -c $(PROJECT_ROOT)/.pre-commit-config.yaml --all-files
	@echo '$(GREEN)Pre-commit hooks passed$(RESET)'

install-hooks: ## Install pre-commit and pre-push git hooks (pre-push runs mypy)
	@$(IN_SERVER) $(POETRY) run pre-commit install -c $(PROJECT_ROOT)/.pre-commit-config.yaml \
	  --hook-type pre-commit --hook-type pre-push

# ============================================================================
# Alembic / Database Migrations
#
# Run INSIDE the already-running api container via `docker compose exec`,
# not on the host: services/juris-api/.env's DB_HOST=postgres is a compose-internal
# hostname that only resolves on the compose network, so a host-run
# `poetry run alembic` fails with "failed to resolve host 'postgres'".
# This mirrors setup.sh's own run_server_migrations() exactly (`compose
# "$SERVER_COMPOSE" exec -T api alembic upgrade head`) -- one source of
# truth for how the DB gets reached, not a second, host-side resolution
# path that silently breaks outside a container.
#
# alembic-revision's generated migration file still lands on the host:
# src/ is a live bind mount (docker/server/docker-compose.yml), not
# baked into the image, so autogenerate's import of the current model
# definitions and the new file it writes both go through the same
# source tree you're editing.
#
# Requires the server stack running (./setup.sh --install --bundle
# server, or make dev) -- these targets attach to it, they don't start
# it. db-setup-role below is unaffected by any of this: it already
# reaches Postgres via `docker exec` into the postgres container
# itself, never through DB_HOST.
# ============================================================================

.PHONY: alembic-upgrade alembic-downgrade alembic-current alembic-check \
        alembic-history alembic-heads alembic-stamp alembic-revision \
        alembic-revision-test-db

alembic-upgrade: ## Apply all pending Alembic migrations
	@$(SERVER_COMPOSE) exec -T $(API_SERVICE) $(ALEMBIC) upgrade head

alembic-downgrade: ## Rollback last Alembic migration (prompts for confirmation)
	@read -p "$(YELLOW)⚠  Downgrade database? [y/N] $(RESET)" and; \
	[ "$$and" = "y" ] || exit 1
	@$(SERVER_COMPOSE) exec -T $(API_SERVICE) $(ALEMBIC) downgrade -1

alembic-current: ## Show current Alembic revision
	@$(SERVER_COMPOSE) exec -T $(API_SERVICE) $(ALEMBIC) current

alembic-history: ## Show Alembic migration history
	@$(SERVER_COMPOSE) exec -T $(API_SERVICE) $(ALEMBIC) history

alembic-heads: ## Show current Alembic heads
	@$(SERVER_COMPOSE) exec -T $(API_SERVICE) $(ALEMBIC) heads

alembic-check: ## Show Alembic check
	@$(SERVER_COMPOSE) exec -T $(API_SERVICE) $(ALEMBIC) check

alembic-stamp: ## Stamp database to a revision [rev=<rev|head>]
ifndef rev
	$(error Usage: make alembic-stamp rev=head)
endif
	@$(SERVER_COMPOSE) exec -T $(API_SERVICE) $(ALEMBIC) stamp $(rev)

alembic-revision: ## Create autogenerated Alembic revision [msg="..."]
ifndef msg
	$(error Usage: make alembic-revision msg="add stations table")
endif
	@$(SERVER_COMPOSE) exec -T $(API_SERVICE) $(ALEMBIC) revision \
	  --autogenerate \
	  -m "$(msg)"

# The same generator against the test database, for a machine whose API or dev
# database must be left alone. Refuses any other database before it does
# anything, and migrates the test database to the current head first.
alembic-revision-test-db: ## Create autogenerated Alembic revision from the test database [msg="..."]
ifndef msg
	$(error Usage: make alembic-revision-test-db msg="add stations table")
endif
	@case "$(TEST_DB_NAME)" in \
	  ?*_test) ;; \
	  *) echo "Refused: '$(TEST_DB_NAME)' is not a test database (its name must end in _test)." >&2; exit 1 ;; \
	esac
	@$(MAKE) --no-print-directory test-db
	@$(IN_SERVER) $(TEST_ENV) DB_NAME=$(TEST_DB_NAME) $(POETRY) run alembic revision \
	  --autogenerate \
	  -m "$(msg)"

# ============================================================================
# Local dev DB role separation
# ============================================================================

.PHONY: db-setup-role db-query token-usage-prune admin-create-first user-set-role authz-compare agent-state-cleanup agent-state-cleanup-confirm conversation-purge conversation-purge-confirm retention-keys-setup retention-verify compliance-hashes compliance-hashes-convert sends-after-restore sends-after-restore-confirm

db-setup-role: ## Create/sync the restricted local-dev runtime role (APP_DB_USER) -- safe to re-run, needed once per Postgres volume
	@chmod +x $(SERVER_DIR)/scripts/bash/setup_app_role.sh
	@$(IN_SERVER) ./scripts/bash/setup_app_role.sh

# Read-only query as APP_DB_USER, safe to auto-allow for Claude Code: the
# script refuses meta-commands and transaction/setting control, then runs
# one read-only transaction (see its header). SQL goes through the
# environment, not the command line, so quotes in it survive make.
db-query: export DB_QUERY_SQL = $(value SQL)
db-query: ## Run one read-only SQL query as the app role [SQL="select ..."]
	@$(IN_SERVER) ./scripts/bash/db_query.sh "$$DB_QUERY_SQL"

# Token usage retention: llm_call_token_usage older than
# TOKEN_USAGE_RETENTION_DAYS, quota counters older than 8 weeks, rate
# counters older than a day, in the database .env names (DB_HOST from
# TEST_SERVICES_HOST, as for rag-eval). Nothing schedules it; run it from
# cron. Dry run by default.
token-usage-prune: ## Prune old token usage rows (dry run; CONFIRM=1 deletes)
	@$(IN_SERVER) DB_HOST=$(TEST_SERVICES_HOST) PYTHONPATH=src $(POETRY) run python scripts/python/prune_token_usage.py $(if $(filter 1,$(CONFIRM)),--yes,)

# Who may do what: packages/authz. A user's role is changed only here, never
# through the API; every change is recorded in user_role_changes. Values go
# through the environment, not the command line, so quotes in them survive.
API_SECRETS_DIR := $(PROJECT_ROOT)/docker/server/secrets
IN_SERVER_CLI = $(IN_SERVER) DB_HOST=$(TEST_SERVICES_HOST) \
	COMPLIANCE_HASH_KEYS_FILE=$(API_SECRETS_DIR)/compliance_hash_keys \
	PURGE_CHAIN_KEYS_FILE=$(API_SECRETS_DIR)/purge_chain_keys PYTHONPATH=src $(POETRY) run python -m

admin-create-first user-set-role: export ROLE_EMAIL = $(value EMAIL)
admin-create-first user-set-role: export ROLE_NAME = $(value ROLE)
admin-create-first user-set-role: export ROLE_REASON = $(value REASON)
admin-create-first user-set-role: export ROLE_BY = $(value BY)

admin-create-first: ## Make a registered user the first admin [EMAIL=... REASON=... BY=... ADDITIONAL=1]
	@$(IN_SERVER_CLI) wiring.cli.user_roles create-first-admin --email "$$ROLE_EMAIL" --reason "$$ROLE_REASON" --by "$$ROLE_BY" $(if $(filter 1,$(ADDITIONAL)),--additional,)

user-set-role: ## Change a user's role [EMAIL=... ROLE=reader|member|admin REASON=... BY=...]
	@$(IN_SERVER_CLI) wiring.cli.user_roles set-role --email "$$ROLE_EMAIL" --role "$$ROLE_NAME" --reason "$$ROLE_REASON" --by "$$ROLE_BY"

# Saved agent state of deleted conversations. The API cleans it up by itself, but
# only once the first run on this database was confirmed here.
agent-state-cleanup: ## Show what saved agent state of deleted chats would be deleted (read-only)
	@$(IN_SERVER_CLI) wiring.cli.agent_state_cleanup

agent-state-cleanup-confirm: export CLEANUP_BY = $(value BY)
agent-state-cleanup-confirm: ## Delete it once and turn the automatic cleanup on (asks first) [BY=...]
	@$(IN_SERVER_CLI) wiring.cli.agent_state_cleanup --confirm --by "$$CLEANUP_BY"

conversation-purge: ## Show which deleted chats would be deleted for good, and which are stuck (read-only)
	@$(IN_SERVER_CLI) wiring.cli.conversation_purge

conversation-purge-confirm: export CLEANUP_BY = $(value BY)
conversation-purge-confirm: ## Delete them and turn purging on, or accept a shorter period (asks first) [BY=...]
	@$(IN_SERVER_CLI) wiring.cli.conversation_purge --confirm --by "$$CLEANUP_BY"

sends-after-restore: ## After a restore: show the approved messages that the backup calls not sent (read-only)
	@$(IN_SERVER_CLI) wiring.cli.sends_after_restore

sends-after-restore-confirm: export CANCEL_REASON = $(value REASON)
sends-after-restore-confirm: export CANCEL_BY = $(value BY)
sends-after-restore-confirm: ## Cancel them, since they may have been sent (asks first) [REASON=... BY=... WAITING=1]
	@$(IN_SERVER_CLI) wiring.cli.sends_after_restore --confirm --reason "$$CANCEL_REASON" --by "$$CANCEL_BY" $(if $(filter 1,$(WAITING)),--waiting,)

retention-keys-setup: ## Create the API's two retention keys as files, keeping those that exist; back them up apart from the database
	@SECRETS_DIR=$(API_SECRETS_DIR) $(SERVER_DIR)/scripts/bash/setup_retention_keys.sh

retention-verify: ## Check the chained record of purges and hash conversions (read-only) [HEAD=<sequence>:<mac>]
	@$(IN_SERVER_CLI) wiring.cli.retention_log $(if $(HEAD),--expect-head $(HEAD))

compliance-hashes: ## Show how many compliance log rows still have a plain hash (read-only)
	@$(IN_SERVER_CLI) wiring.cli.compliance_hashes

compliance-hashes-convert: export CLEANUP_BY = $(value BY)
compliance-hashes-convert: export HASHES_BACKUP = $(abspath $(value BACKUP))
compliance-hashes-convert: ## Convert them to keyed hashes, in one transaction (asks first) BACKUP=<pg_dump -Fc file> [BY=...]
	@$(IN_SERVER_CLI) wiring.cli.compliance_hashes --convert --backup "$$HASHES_BACKUP" --by "$$CLEANUP_BY"

authz-compare: ## Compare the old policy tables with the access policy, for this database (read-only)
	@$(IN_SERVER_CLI) wiring.cli.compare_authz

# ============================================================================
# Floci Resource Inspection
# ============================================================================

.PHONY: ls-s3 ls-api-id ls-api-key ls-api ls-resources ls-s3-objects floci-env

# For ad-hoc aws/terraform/sam commands against Floci, instead of retyping
# the dummy credentials: eval "$$(make -s floci-env)"
floci-env: ## Print export lines for the Floci AWS env (eval "$$(make -s floci-env)")
	@echo 'export AWS_ACCESS_KEY_ID=test AWS_SECRET_ACCESS_KEY=test AWS_DEFAULT_REGION=$(AWS_REGION) AWS_ENDPOINT_URL=$(ENDPOINT)'


ls-s3: _require-dev ## List Floci S3 buckets
	@$(AWS_ENV) aws s3 ls

ls-api-id: _require-dev ## List Floci API Gateway REST APIs
	@$(AWS_ENV) aws apigateway get-rest-apis \
	  --query 'items[*].[name,id]' \
	  --output table

ls-api-key: _require-dev ## Show API key for configured API
	@API_ID=$$($(AWS_ENV) aws apigateway get-rest-apis \
	  --query "items[?name=='$(API_NAME)'].id | [0]" \
	  --output text); \
	USAGE_PLAN_ID=$$($(AWS_ENV) aws apigateway get-usage-plans \
	  --query "items[?apiStages[?apiId=='$$API_ID']].id | [0]" \
	  --output text); \
	API_KEY_ID=$$($(AWS_ENV) aws apigateway get-usage-plan-keys \
	  --usage-plan-id $$USAGE_PLAN_ID \
	  --query "items[0].id" \
	  --output text); \
	API_KEY_VALUE=$$($(AWS_ENV) aws apigateway get-api-key \
	  --api-key $$API_KEY_ID \
	  --include-value \
	  --query 'value' \
	  --output text); \
	BLUE='\033[34m'; \
	RESET='\033[0m'; \
	echo "+------------------------------------------------------------------------+"; \
	echo "|  API Key Lookup                                                        |"; \
	echo "+------------------------+-----------------------------------------------+"; \
	printf "|  %b%-20s%b  |  %b%-38s%b  |\n" \
	  "$$BLUE" "$(API_NAME)" "$$RESET" \
	  "$$BLUE" "$$API_KEY_VALUE" "$$RESET"; \
	echo "+------------------------+-----------------------------------------------+"

ls-api: ls-api-id ls-api-key ## List API IDs and keys

ls-resources: ls-s3 ls-api-id ## List Floci resources

ls-s3-objects: _require-dev ## List objects in S3_BUCKET [S3_BUCKET=<name>]
	@echo "$(CYAN)Listing objects in: $(S3_BUCKET)$(RESET)"
	@$(AWS_ENV) aws s3 ls s3://$(S3_BUCKET) --recursive

# ============================================================================
# CloudFormation / SAM
# ============================================================================

.PHONY: cf-build cf-deploy cf-status cf-logs cf-delete

cf-build: ## Build SAM application
	@$(IN_SERVER) $(SAM) build \
	  --template-file $(PROJECT_ROOT)/$(TEMPLATE)

cf-deploy: _require-floci cf-build ## Build and deploy SAM stack
	@$(IN_SERVER) $(AWS_ENV) $(SAM) deploy \
	  --template-file $(BUILD_TEMPLATE) \
	  --stack-name $(STACK_NAME) \
	  --resolve-s3 \
	  --capabilities CAPABILITY_NAMED_IAM CAPABILITY_AUTO_EXPAND \
	  --region $(AWS_REGION) \
	  --no-confirm-changeset \
	  --no-fail-on-empty-changeset

cf-status: ## Show CloudFormation stack status
	@$(AWS_ENV) aws cloudformation describe-stacks \
	  --stack-name $(STACK_NAME)

cf-logs: ## Show CloudFormation stack events
	@$(AWS_ENV) aws cloudformation describe-stack-events \
	  --stack-name $(STACK_NAME) \
	  --output table

cf-delete: ## Clean local SAM artifacts (does not delete the deployed stack)
	@echo "$(RED)Cleaning local SAM artifacts for stack: $(STACK_NAME)$(RESET)"
	@$(MAKE) clean-local || true

# ============================================================================
# Terraform / IaC (multi-cloud Phase 1 -- AWS only today)
# ============================================================================

.PHONY: iac-init iac-plan iac-apply iac-output iac-destroy

iac-init: ## Initialize the Terraform working directory
	@cd $(TF_DIR) && terraform init

iac-plan: iac-init ## Show the Terraform execution plan [PROVIDER=aws]
	@cd $(TF_DIR) && $(AWS_ENV) terraform plan \
	  -var-file=$(TFVARS) \
	  -var="provider_name=$(PROVIDER)"

iac-apply: _require-floci iac-init ## Apply the Terraform configuration [PROVIDER=aws]
	@cd $(TF_DIR) && $(AWS_ENV) terraform apply \
	  -var-file=$(TFVARS) \
	  -var="provider_name=$(PROVIDER)" \
	  -auto-approve

iac-output: ## Show Terraform outputs
	@cd $(TF_DIR) && terraform output

iac-destroy: ## Destroy Terraform-managed infrastructure [PROVIDER=aws]
	@cd $(TF_DIR) && $(AWS_ENV) terraform destroy \
	  -var-file=$(TFVARS) \
	  -var="provider_name=$(PROVIDER)" \
	  -auto-approve

# ============================================================================
# Testing
# ============================================================================

.PHONY: test test-root test-unit test-smoke test-e2e test-timing \
        test-cov test-failed test-path test-watch test-rag-off rag-test rag-eval gateway-test authz-test crypto-test crypto-new-key

# Tests run on the host, but services/juris-api/.env names Postgres and Redis by their
# compose hostnames (DB_HOST=postgres, REDIS_HOST=redis), which only resolve
# inside the compose network -- so smoke/e2e tests failed on the host with
# "Temporary failure in name resolution". Both services publish their
# ports to the host (docker/dependencies/docker-compose-{postgres,redis}.yml),
# so tests reach them via TEST_SERVICES_HOST instead. Env vars override
# .env; unit tests use SQLite and are unaffected. Override if your
# services are elsewhere: make test-e2e TEST_SERVICES_HOST=<host>
# Ollama (LLM_LOCAL_BASE_URL=http://ollama:11434) and the OTel collector
# (otel-collector:4317) have the same problem and also publish their ports,
# so they get the same treatment.
TEST_SERVICES_HOST ?= localhost
TEST_ENV := DB_HOST=$(TEST_SERVICES_HOST) \
            REDIS_HOST=$(TEST_SERVICES_HOST) \
            LLM_LOCAL_BASE_URL=http://$(TEST_SERVICES_HOST):11434 \
            OTEL_EXPORTER_OTLP_ENDPOINT=http://$(TEST_SERVICES_HOST):4317
# Tests that touch a real database use their own, never the dev one: they
# write and clean up rows, and a cleanup once deleted the dev audit log
# (docs/debug/2026-12-07-compliance-log-data-loss.md). `make test-db`
# creates and migrates it; tests/db_guard.py refuses any database whose
# name doesn't end in _test.
TEST_DB_NAME ?= $(shell grep -E '^DB_NAME=' $(SERVER_DIR)/.env 2>/dev/null | tail -n1 | cut -d= -f2)_test
PYTEST := $(TEST_ENV) DB_NAME=$(TEST_DB_NAME) $(POETRY) run pytest
# Suites with a real database (smoke, e2e) still read
# services/juris-api/.env for the DB credentials (TEST_READS_DOTENV=1); the unit
# suite never does (services/juris-api/conftest.py gives it dummy values). In CI every
# DB setting is an explicit env var (services/juris-api/docs/testing.md).
PYTEST_DB := TEST_READS_DOTENV=1 $(PYTEST)

# Optional path/module selector
TARGET ?=

.PHONY: test-db
test-db: ## Create/migrate the disposable test database (<DB_NAME>_test) -- idempotent
	@TEST_DB_NAME=$(TEST_DB_NAME) $(SERVER_DIR)/scripts/bash/setup_test_db.sh >/dev/null
	@$(IN_SERVER) $(TEST_ENV) DB_NAME=$(TEST_DB_NAME) $(POETRY) run alembic upgrade head

test: test-db ## Run all tests, backend, juris_rag, mcp-gateway and juris_authz [TARGET=<backend path>]
	@$(IN_SERVER) $(PYTEST_DB) $(TARGET) -v -s
	@if [ -z "$(TARGET)" ]; then $(MAKE) --no-print-directory rag-test gateway-test authz-test crypto-test; fi

# packages/rag's tests (unit tests: no DB, no models downloaded),
# with only packages/rag/src importable. TARGET is relative to
# packages/rag/ (e.g. tests/unit/ingestion).
rag-test: ## Run packages/rag tests [TARGET=<path under packages/rag>]
	@$(IN_RAG) $(RAG_VENV_BIN)/pytest $(if $(TARGET),"$(TARGET)",tests) -v

# services/mcp-gateway's tests: real sockets on localhost, and a Postgres
# container of their own for the audit (Docker is needed). The flow
# from the API through the gateway is tests/e2e/test_mcp_gateway.py (test-e2e).
gateway-test: ## Run services/mcp-gateway tests [TARGET=<path under services/mcp-gateway>]
	@$(IN_GATEWAY) $(RAG_VENV_BIN)/pytest $(if $(TARGET),"$(TARGET)",tests) -v

# packages/authz's tests: the policy, the engine and the loader. No I/O.
authz-test: ## Run packages/authz tests [TARGET=<path under packages/authz>]
	@$(IN_AUTHZ) $(RAG_VENV_BIN)/pytest $(if $(TARGET),"$(TARGET)",tests) -v

# packages/crypto's tests: encryption, key rings, keyed hashes, chain. No I/O.
crypto-test: ## Run packages/crypto tests [TARGET=<path under packages/crypto>]
	@$(IN_CRYPTO) $(RAG_VENV_BIN)/pytest $(if $(TARGET),"$(TARGET)",tests) -v

crypto-new-key: ## Print a new key line for a key file [KEY_ID=<name>]
	@$(IN_CRYPTO) $(RAG_VENV_BIN)/python -m juris_crypto "$(KEY_ID)"

# The golden-dataset retrieval gate (what rag-eval.yaml runs nightly),
# against the database the tests use. The corpus must be ingested first
# (rag-eval.yaml: python -m wiring.cli.ingest_offline <raw_datasets dir>).
# evaluate_rag_retrieval.py is a backend composition root (it builds the
# stores with the backend's persistence), so it runs from services/juris-api.
RAG_EVAL_MODE ?= full
rag-eval: ## Golden-dataset retrieval eval [RAG_EVAL_MODE=full|keyword_only|no_rerank]
	@$(IN_SERVER) $(TEST_ENV) $(POETRY) run python scripts/python/evaluate_rag_retrieval.py --mode $(RAG_EVAL_MODE)

# Repo-level tests (e.g. Claude hooks) live in the root tests/ dir, outside
# services/juris-api/, so they run from the repo root with the root venv's pytest.
test-root: ## Run repo-root tests/ [TARGET=<path>]
	@target="$(TARGET)"; \
	if [ -z "$$target" ]; then \
		$(PROJECT_ROOT)/.venv/bin/pytest $(PROJECT_ROOT)/tests -v; \
	elif [ -e "$${target%%::*}" ]; then \
		$(PROJECT_ROOT)/.venv/bin/pytest "$(TARGET)" -v; \
	else \
		$(PROJECT_ROOT)/.venv/bin/pytest "$(PROJECT_ROOT)/tests/$(TARGET)" -v; \
	fi

test-unit: ## Run unit tests, backend, juris_rag, mcp-gateway and juris_authz [TARGET=<backend path>]
	@$(IN_SERVER) if [ -z "$(TARGET)" ]; then \
		$(PYTEST) tests/unit -v -s && $(MAKE) -C $(PROJECT_ROOT) --no-print-directory rag-test gateway-test authz-test crypto-test; \
	elif [ -e "$(TARGET)" ]; then \
		$(PYTEST) "$(TARGET)" -v -s; \
	else \
		$(PYTEST) "tests/unit/$(TARGET)" -v -s; \
	fi

# Without TARGET, the timing tests (wall-clock bounds, marker `timing`) are
# left out: they flake under load. Run them alone with `make test-timing`.
test-e2e: test-db ## Run e2e tests, less the timing tests [TARGET=<path>]
	@$(IN_SERVER) if [ -z "$(TARGET)" ]; then \
		$(PYTEST_DB) tests/e2e -m "not timing" -v; \
	elif [ -e "$(TARGET)" ]; then \
		$(PYTEST_DB) "$(TARGET)" -v; \
	else \
		$(PYTEST_DB) "tests/e2e/$(TARGET)" -v; \
	fi

test-timing: test-db ## Run the timing e2e tests alone (wall-clock bounds; keep the machine idle)
	@$(IN_SERVER) $(PYTEST_DB) tests/e2e -m timing -v

test-live-messaging: test-db ## Live email/Slack send tests (sandbox up first; services/juris-api/docs/testing/messaging-live-test.md) [TARGET=<path>]
	@$(IN_SERVER) RUN_LIVE_MESSAGING=1 $(PYTEST_DB) $(if $(TARGET),"$(TARGET)",tests/e2e/live_messaging) -m live_messaging -v

slack-test-check: ## Check the Slack test bot, token and channel (services/juris-api/docs/testing/slack-test-workspace-setup.md)
	@$(IN_SERVER) $(POETRY) run python scripts/python/slack_test_check.py

test-smoke: test-db ## Run smoke tests [TARGET=<path>]
	@$(IN_SERVER) if [ -z "$(TARGET)" ]; then \
		$(PYTEST_DB) tests/smoke -v -s; \
	elif [ -e "$(TARGET)" ]; then \
		$(PYTEST_DB) "$(TARGET)" -v -s; \
	else \
		$(PYTEST_DB) "tests/smoke/$(TARGET)" -v -s; \
	fi

test-cov: ## Run unit tests with coverage [TARGET=<path>]
	@$(IN_SERVER) $(PYTEST) tests/unit$(if $(TARGET),/$(TARGET),) \
	  -v \
	  --cov=src \
	  --cov-report=term-missing \
	  --cov-report=html \
	  --cov-report=xml

test-failed: test-db ## Re-run previously failed tests
	@$(IN_SERVER) $(PYTEST) --lf -v

# Unit + e2e + smoke with RAG off: the second leg of the CI matrix. Tests
# marked requires_rag are skipped with "requires RAG_ENABLED=true"; any other
# test that reaches retrieval, embeddings or the reranker fails.
test-rag-off: test-db ## Unit, e2e and smoke tests with RAG_ENABLED=false, plus juris_rag's [TARGET=<backend path>]
	@$(IN_SERVER) RAG_ENABLED=false $(PYTEST_DB) $(if $(TARGET),$(TARGET),tests/unit tests/e2e tests/smoke) -v
	@if [ -z "$(TARGET)" ]; then RAG_ENABLED=false $(MAKE) --no-print-directory rag-test; fi

test-path: test-db ## Run any test path [TARGET=<path>]
ifndef TARGET
	$(error Usage: make test-path TARGET=<path>)
endif
	@$(IN_SERVER) $(PYTEST_DB) "$(TARGET)" -v

test-watch: ## Watch unit tests [TARGET=<path>]
	@$(IN_SERVER) $(POETRY) run ptw \
	  $(if $(TARGET),$(TARGET),tests/unit)

# ============================================================================
# Local Cleanup / Reset
# ============================================================================

.PHONY: clean-local restart-hard

clean-local: ## Remove local SAM build artifacts
	@echo "$(CYAN)Cleaning SAM artifacts...$(RESET)"
	@rm -rf $(SERVER_DIR)/.aws-sam

restart-hard: ## Reset SAM artifacts and redo post-install steps (run setup.sh --reinstall --mode dev first)
	@echo "$(YELLOW)HARD RESET — SAM artifacts and post-install steps$(RESET)"
	@echo "   (stacks are ./setup.sh's job: run ./setup.sh --reinstall --mode dev first)"
	@echo ''
	@echo "1) Cleaning SAM artifacts..."
	@$(MAKE) clean-local || true
	@echo "2) Setting up local dev DB role separation..."
	@$(MAKE) db-setup-role
	@echo "3) Pulling the Ollama model..."
	@$(MAKE) llm-pull
	@echo "4) Applying database migrations..."
	@$(MAKE) alembic-upgrade
	@echo "5) Deploying SAM stack..."
	@$(MAKE) cf-deploy MODE=dev

# ============================================================================
# Development Mode
#
# Stack lifecycle is owned by ./setup.sh. Run
#   ./setup.sh --install --mode dev
# first; the targets below are the Makefile-native steps that follow it.
# ============================================================================

.PHONY: dev-build dev-deploy dev

dev-build: ## Build development SAM application
	@$(MAKE) cf-build MODE=dev

dev-deploy: ## Deploy development SAM stack
	@$(MAKE) cf-deploy MODE=dev

dev: ## Post-install dev steps (DB role, model pull, migrations, deploy) after setup.sh --install --mode dev
	@$(MAKE) db-setup-role
	@$(MAKE) llm-pull
	@$(MAKE) alembic-upgrade
	@$(MAKE) dev-deploy

# ============================================================================
## Web client (clients/web)
# ============================================================================
# Next.js 15 App Router. Production image joins juris_ai_network and calls
# FastAPI as http://api:8000/api/v1 — start the server stack first.
# ============================================================================

.PHONY: web-install web-dev web-lint web-typecheck web-test web-test-theme \
	web-e2e web-design-capture web-build web-docker-build web-up web-up-dev \
	web-down web-logs web-restart web-shell web-clean web-ci web-api-types openapi-dump \
	web-layout-build web-layout-test web-layout-update readme-screenshots web-check

web-install: ## Install clients/web npm dependencies from the lockfile
	@echo '$(CYAN)Installing web dependencies...$(RESET)'
	@cd $(WEB_DIR) && npm ci
	@echo '$(GREEN)Web dependencies installed$(RESET)'

web-dev: ## Run the Next.js dev server on :3100
	@cd $(WEB_DIR) && npm run dev

web-lint: ## ESLint clients/web (max-warnings=0)
	@cd $(WEB_DIR) && npm run lint

web-typecheck: ## TypeScript check clients/web
	@cd $(WEB_DIR) && npm run typecheck

openapi-dump: ## Write the API's OpenAPI spec to clients/web/openapi/openapi.json (in process)
	@$(IN_SERVER) PYTHONPATH=src $(POETRY) run python scripts/python/dump_openapi.py

web-api-types: ## Regenerate OpenAPI TypeScript types for clients/web
	@echo '$(CYAN)Generating web OpenAPI types...$(RESET)'
	@cd $(WEB_DIR) && npm run api:types
	@echo '$(GREEN)Wrote clients/web/src/types/openapi.d.ts$(RESET)'

web-test: ## Vitest unit tests for clients/web
	@cd $(WEB_DIR) && npm test

web-test-theme: ## Theme palettes, contrast, storage, and provider tests
	@cd $(WEB_DIR) && npm test -- src/config/theme.test.ts src/features/theme

web-e2e: ## Playwright e2e (mocked BFF; config in tests/e2e/)
	@cd $(WEB_DIR) && npm run e2e

web-design-capture: ## Playwright design reference PNGs (tests/design/)
	@cd $(WEB_DIR) && npm run design:capture

web-build: ## Production Next.js build (standalone)
	@cd $(WEB_DIR) && npm run build

web-docker-build: ## Build the web image via docker/clients/docker-compose.yml
	@echo '$(CYAN)Building web image...$(RESET)'
	@$(CLIENTS_COMPOSE) build web
	@echo '$(GREEN)Web image built$(RESET)'

web-up: ## Build and run the production web container in the background
	@echo '$(CYAN)Starting web (production)...$(RESET)'
	@$(CLIENTS_COMPOSE) up -d --build web
	@echo '$(GREEN)Web is up at http://127.0.0.1:$(or $(WEB_PORT),3100)$(RESET)'

web-up-dev: ## Run web with the Compose dev profile (bind-mount, hot reload)
	@echo '$(CYAN)Starting web (dev profile)...$(RESET)'
	@$(CLIENTS_COMPOSE) --profile dev up -d --build web-dev
	@echo '$(GREEN)Web dev is up at http://127.0.0.1:$(or $(WEB_PORT),3100)$(RESET)'

web-down: ## Stop web Compose services
	@$(CLIENTS_COMPOSE) --profile dev down --remove-orphans

web-logs: ## Tail web container logs
	@$(CLIENTS_COMPOSE) logs -f web

web-restart: ## Restart the production web container
	@$(CLIENTS_COMPOSE) restart web

web-shell: ## Shell into the production web container
	@$(CLIENTS_COMPOSE) exec web sh

web-clean: ## Remove web build output, node_modules, and the local image
	@echo '$(CYAN)Cleaning web artifacts...$(RESET)'
	@rm -rf $(WEB_DIR)/node_modules $(WEB_DIR)/.next $(WEB_DIR)/coverage \
	  $(WEB_DIR)/playwright-report $(WEB_DIR)/test-results
	@docker image rm $(WEB_IMAGE) >/dev/null 2>&1 || true
	@echo '$(GREEN)Web artifacts removed$(RESET)'

web-ci: ## Lint, typecheck, test, and build clients/web (pre-PR)
	@echo '$(CYAN)Running web CI...$(RESET)'
	@$(MAKE) openapi-dump
	@$(MAKE) web-api-types
	@git diff --exit-code -- clients/web/src/types/openapi.d.ts clients/web/openapi/openapi.json
	@$(MAKE) web-lint
	@$(MAKE) web-typecheck
	@$(MAKE) web-test
	@$(MAKE) web-test-theme
	@$(MAKE) web-build
	@echo '$(GREEN)Web CI passed$(RESET)'

# Layout suite (clients/web/tests/layout): every route at 1440/1024/390, light
# and dark, against a production build, inside the official Playwright image at
# the version package-lock.json pins, so screenshot baselines are byte-stable.
# It builds into its own dist dir (.next-layout), so a dev server or another
# build rewriting .next mid-run can't serve it stale chunks.
WEB_PLAYWRIGHT_VERSION ?= $(shell node -p "require('$(WEB_DIR)/package-lock.json').packages['node_modules/@playwright/test'].version" 2>/dev/null)
WEB_PLAYWRIGHT_IMAGE ?= mcr.microsoft.com/playwright:v$(WEB_PLAYWRIGHT_VERSION)-noble
WEB_PLAYWRIGHT_DOCKER = docker run --rm --init --ipc=host \
	--user "$$(id -u):$$(id -g)" -e HOME=/tmp -e CI=1 \
	-e NEXT_DIST_DIR=.next-layout \
	-v "$(WEB_DIR):/work" -w /work
WEB_LAYOUT_RUN = $(WEB_PLAYWRIGHT_DOCKER) -e LAYOUT_VISUAL=1 $(WEB_PLAYWRIGHT_IMAGE) \
	npx playwright test --config tests/layout/playwright.config.ts

# next build rewrites next-env.d.ts to point at its dist dir; restore it.
web-layout-build:
	@cd $(WEB_DIR) && cp next-env.d.ts .next-env.d.ts.keep \
		&& NEXT_DIST_DIR=.next-layout npm run build; status=$$?; \
		mv .next-env.d.ts.keep next-env.d.ts; exit $$status

web-layout-test: web-layout-build ## Layout suite + screenshot baselines in the Playwright image (report: clients/web/playwright-report/layout)
	@echo '$(CYAN)Running the web layout suite in $(WEB_PLAYWRIGHT_IMAGE)...$(RESET)'
	@$(WEB_LAYOUT_RUN)
	@echo '$(GREEN)Web layout suite passed$(RESET)'

web-layout-update: web-layout-build ## Regenerate the layout screenshot baselines (review the PNG diff before committing)
	@echo '$(CYAN)Updating web layout baselines in $(WEB_PLAYWRIGHT_IMAGE)...$(RESET)'
	@$(WEB_LAYOUT_RUN) --update-snapshots
	@echo '$(GREEN)Baselines written to clients/web/tests/layout/__screenshots__$(RESET)'

# README screenshots (clients/web/tests/readme): same build and image as the
# layout suite, fictional data, then palette PNGs under 300 KB. Playwright
# clears test-results/readme (raw captures in shots/) at the start of a run.
README_SCREENSHOTS_DIR ?= docs/images/readme

readme-screenshots: web-layout-build ## Regenerate the README screenshots in docs/images/readme (mocked, fictional data)
	@echo '$(CYAN)Capturing README screenshots in $(WEB_PLAYWRIGHT_IMAGE)...$(RESET)'
	@$(WEB_PLAYWRIGHT_DOCKER) $(WEB_PLAYWRIGHT_IMAGE) \
		npx playwright test --config tests/readme/playwright.config.ts
	@cd $(WEB_DIR) && node tests/readme/optimise.mjs test-results/readme/shots $(CURDIR)/$(README_SCREENSHOTS_DIR)
	@echo '$(GREEN)Screenshots written to $(README_SCREENSHOTS_DIR)$(RESET)'

web-check: ## Lint, typecheck, unit tests, build, and the layout suite for clients/web
	@$(MAKE) web-lint
	@$(MAKE) web-typecheck
	@$(MAKE) web-test
	@$(MAKE) web-build
	@$(MAKE) web-layout-test
	@echo '$(GREEN)Web check passed$(RESET)'

# ===
# Utilities
# ===
.PHONY: project-tree

project-tree: ## Show current project directory
	$(IN_SERVER) tree -a -I '__pycache__|*.pyc|.git|.pytest_cache|.volumes|.venv|.vscode|.aws-sam|floci*|node_modules|htmlcov|*.egg-info|dist|build|.ruff_cache|.mypy_cache'

# ============================================================================
# Help
# ============================================================================

.PHONY: help

help: ## Show available Make targets
	@echo ''
	@echo '$(CYAN)$(BOLD)Juris AI — Make Targets$(RESET)'
	@echo ''

	@if [ "$(_FLOCI_UP)" = "yes" ]; then \
	  echo "  $(GREEN)Active env:$(RESET) $(BOLD)dev$(RESET)  (Floci detected)"; \
	else \
	  echo "  $(YELLOW)Active env:$(RESET) $(BOLD)snd$(RESET)  (Floci not detected)"; \
	fi

	@echo "  Override: $(YELLOW)make <target> MODE=dev|snd$(RESET)"
	@echo ''
	@echo '$(YELLOW)Usage:$(RESET)'
	@echo '  $(GREEN)make <target>$(RESET) [MODE=dev|snd]'
	@echo ''

	@awk 'BEGIN {FS = ":.*?## "} \
	  /^## / { \
	    printf "\n$(CYAN)%s$(RESET)\n", substr($$0, 4) \
	  } \
	  /^[a-zA-Z_-]+:.*?##/ { \
	    printf "  $(YELLOW)%-22s$(RESET) %s\n", $$1, $$2 \
	  }' $(MAKEFILE_LIST)

	@echo ''
	@echo '$(YELLOW)Stack lifecycle is not a make target - use ./setup.sh:$(RESET)'
	@echo '  ./setup.sh --install   --dependency postgres|redis|floci'
	@echo '  ./setup.sh --install   --bundle server|observability|development'
	@echo '  ./setup.sh --reinstall --bundle <bundle>   (recreate; server = rebuild + restart)'
	@echo '  ./setup.sh --cleanup   --bundle <bundle>   (stop, keep data)'
	@echo '  ./setup.sh --uninstall --bundle <bundle>   (also removes data; destructive, asks to confirm)'
	@echo '  ./setup.sh --help'
	@echo '  Then: make db-setup-role, make llm-pull, make alembic-upgrade (or make dev)'
	@echo ''
	@echo "  Run $(GREEN)make env-info$(RESET) to see resolved configuration."
	@echo ''
