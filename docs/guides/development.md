# Juris-AI Development Guide

The **Makefile is the primary entry point** for testing, code quality, database migrations, SAM/Terraform deployment, and inspecting the running stack (logs, shells, container status).

**Installing, starting, stopping, reinstalling and removing the Docker stacks is done by [`setup.sh`](../../setup.sh) at the repo root, not by `make`.** Run it, like every `make` command in this guide, from the repo root — e.g. `./setup.sh --install --mode dev`; `./setup.sh --help` lists every option. The sections below say which commands are `make` and which are `setup.sh`.

The `Makefile` lives at the repo root (next to `setup.sh`) and runs the Python tooling — Poetry, Alembic, pytest, Ruff, SAM, and the `services/juris-api/scripts/` helpers — inside `services/juris-api/` for you. `TARGET=` paths in the test targets are therefore relative to `services/juris-api/` (for example `tests/unit/application/services/test_user.py`).

You generally should not need to run raw Docker, Poetry, Alembic, SAM, or AWS CLI commands for normal development.

The Makefile also auto-detects the active environment from Floci health.

> Floci is a drop-in, MIT-licensed local AWS emulator that replaced
> LocalStack here. It serves the same
> `/_localstack/health` endpoint for compatibility. Most internal
> Makefile identifiers were renamed to match (`FLOCI_HEALTH_URL`,
> `_FLOCI_UP`) — the `ls-*` target names, and `make env-info`'s/`make help`'s
> printed labels below were deliberately left as "LocalStack" (see
> the repo-wide LocalStack sweep for the reasoning per item).

---

## Where to look for what

This guide covers **workflow** (commands, environments, troubleshooting). For **architecture**:

| Document | Authoritative for |
|---|---|
| [`docs/architecture/overview.md`](../architecture/overview.md) | Intended/target design, with inline "Implementation note" callouts describing how the code realizes it |
| [`services/juris-api/docs/api.md`](../../services/juris-api/docs/api.md) | REST API surface reference |
| [`services/juris-api/docs/user-memory.md`](../../services/juris-api/docs/user-memory.md) | Cross-conversation user memory: consent/retention model, write/read path design, deliberate behaviours |
| [`services/juris-api/src/agentic/README.md`](../../services/juris-api/src/agentic/README.md) | Current, real behavior of planning/orchestration/execution/agents/tools — read this to debug a live agent request |
| [`services/juris-api/docs/configuration.md`](../../services/juris-api/docs/configuration.md) | Runtime settings and feature flags |
| [`packages/rag/README.md`](../../packages/rag/README.md) | Current, real behavior of ingestion/indexing/retrieval/evaluation, the package's public API and how the backend wires it — read this to debug a retrieval-quality issue |

When `overview.md` and a module README disagree, the module README
wins — it documents what the code does today, not what it was
designed to do.

Known architecture and security gaps are tracked privately by the maintainers.

---

## Project overview

The technical overview that used to open the root README. The README is now
written for users; this part is for people running and changing the code.

[![License: AGPL v3](https://img.shields.io/badge/License-AGPL%20v3-blue.svg)](../../LICENSE)
![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)

### Technical capabilities

- **Retrieval-backed legal research** — hybrid vector + keyword retrieval over the legal corpus, reranked for relevance, with an answer-quality gate that scores answers against the retrieved evidence
- **Contract review** — a dedicated contract agent analyzes contract text for risks, ambiguities, and obligations
- **Human-in-the-loop approval for outbound messages** — sending an email or Slack message pauses execution for a human approval decision (LangGraph interrupt/resume); reading mail or a channel doesn't pause. Only the user who made the request can approve, reject or edit the draft, and it is sent at most once. Messaging is off by default: set `ENABLE_MESSAGING_TOOLS=true` and point `MCP_GMAIL_SERVER_URL` / `MCP_SLACK_SERVER_URL` at your messaging MCP servers
- **Input screening** — each chat message is checked for prompt attacks before any model acts on it (`INPUT_GUARD_ENABLED`, on by default): a heuristic layer rejects (422 `INPUT_REJECTED`), and a classifier on Groq flags; by default it only logs and counts (`INPUT_GUARD_CLASSIFIER_ACTION=monitor`, because it flags some pasted contract clauses). See [`services/juris-api/docs/configuration.md`](../../services/juris-api/docs/configuration.md)
- **PII redaction stage** — a Presidio-based output review with custom Indian ID recognizers (PAN, Aadhaar)
- **Tamper-proof audit trail** — every request and decision is logged in a way that can't be edited or deleted afterward, independent of your chat history
- **Usage controls** — per-user request rate limiting and a daily token-quota check
- **Streaming responses** — `POST /chat/stream` delivers answers over Server-Sent Events
- **Ready for real cloud deployment** — Terraform and AWS SAM/CloudFormation paths, both tested against a local AWS emulator before you touch real infrastructure

### Quick start notes

`./setup.sh` with no arguments is the quickest install. The first run builds the image locally (a few minutes); this will switch to a fast image pull once the first versioned release is published. `setup.sh` generates real secrets, asks only for a `GROQ_API_KEY` ([get one here](https://console.groq.com/keys); optional, press Enter to use only the local model, which needs Ollama from the `development` bundle and `make llm-pull`), and waits for a real health check before printing the URL.

- Swagger UI: http://localhost:8001/docs
- Web app: `make web-up` (production container) or `make web-dev` (dev server on :3100); see [`clients/web/README.md`](../../clients/web/README.md)

### Deployment tiers

| Tier                                   | What                                                                                                                                                      | Best for                                                       |
| -------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------- |
| **1 — `setup.sh`**                     | Auto-generates secrets, asks only for an optional `GROQ_API_KEY`, waits for a real health check                                                                    | Just want it running                                           |
| **2 — Manual configuration**           | `cp services/juris-api/env.example services/juris-api/.env`, fill in every value yourself, then start the stacks with `./setup.sh --install` (compose files live under `docker/`) | Full control over configuration, or scripting your own install |

Running from source and tests are in the numbered sections below; a cloud deploy (Terraform/AWS SAM) is in section 10.

### Architecture

Under the hood, a multi-agent system plans, researches, and reasons before answering, with a privacy and safety review stage (harmful-content check, PII redaction) on generated responses; a response the review can't clear, including when the safety check itself can't complete, is regenerated once and otherwise replaced with a fixed refusal. Full technical breakdown: [`docs/architecture/overview.md`](../architecture/overview.md); per-component workflows live in `services/juris-api/src/agentic/*/README.md` and [`packages/rag/README.md`](../../packages/rag/README.md).

### Repository layout

```text
juris-ai/
├── services/
│   ├── juris-api/              # FastAPI backend -- source, tests, Poetry project
│   └── mcp-sandbox-messaging/  # Sandbox messaging MCP server for the live messaging tests
├── packages/
│   └── rag/            # juris-rag: ingestion, embeddings, hybrid retrieval, rerank, evals
├── clients/
│   ├── web/           # Next.js web app (auth, chat, citations, settings)
│   └── juris-ai-brand/ # Logo, wordmark and icon sources
├── docker/
│   ├── server/         # Backend app Docker Compose stack + Dockerfile
│   ├── dependencies/   # Postgres, Redis, Floci (local AWS emulator) stacks
│   ├── development/    # Ollama (local LLM), SearXNG, MCP stacks
│   ├── observability/  # OTel collector, Prometheus, Tempo, Grafana
│   └── clients/        # Web client compose overlay + Dockerfile
├── docs/               # Project-wide: architecture, guides, runbooks, debug write-ups, README images
├── iac/
│   ├── terraform/      # Multi-cloud IaC (AWS built and parity-tested; GCP/Azure are stubs)
│   └── cloud/          # AWS SAM/CloudFormation templates (original deploy path)
├── legal/              # Commercial licensing terms
├── tests/              # Repo-level tests (Claude Code hooks) -- `make test-root`
├── setup.sh           # Installer and stack lifecycle (install/reinstall/cleanup/uninstall)
└── Makefile           # Build, test, lint, migrate, deploy -- run `make help` from here
                       # Configuration template: services/juris-api/env.example
```

The web client (sidebar, Library, Matters, routes) is described in [`clients/web/README.md`](../../clients/web/README.md).

### Data processing & privacy

Describes what the code actually does — not a legal privacy policy. If you deploy this for others, you own your own compliance obligations.

| What                      | Detail |
| ------------------------- | ------ |
| LLM inference             | The local Ollama model by default. Chat messages + retrieved context go to **Groq**, **xAI**, **Anthropic** or **Google (Gemini)** when a role or user picks one (Google may use free-tier content to improve its products: use a paid-tier key); judges, summaries and memory extraction go to **Groq** whenever it has a key |
| Web search                | **SearXNG** (self-hosted, `docker/development/`), which forwards queries to Google/Bing/Yahoo — only when the web-research tool runs. A Brave client exists but isn't wired in |
| Tracing                   | **LangSmith** — off by default; inputs, outputs and error text are hidden when enabled |
| PII redaction             | Presidio-based, on generated output only; custom `IN_PAN`/`IN_AADHAAR` recognizers |
| Local data                | Legal corpus is local public-domain PDFs (`packages/rag/tests/datasets/rag/raw_datasets/`); local Ollama model runs on your own infra |
| Retention                 | No automatic deletion — conversations/messages persist in Postgres until you remove them |
| Cross-conversation memory | Off by default (opt-in). When a user turns it on, short preference/profile facts they state are saved and reused in later conversations, sent to the LLM provider on every request that injects them; turning it off deletes them immediately. Unlike conversation history, saved memories DO expire automatically (sliding retention window). See [`services/juris-api/docs/user-memory.md`](../../services/juris-api/docs/user-memory.md) |

### Feature configuration

RAG and where the planner's model runs are runtime settings: both modes of
each are supported, and an admin switches them on a running server (Settings
→ System, or the admin settings API), no restart. With nothing configured
the behaviour is the original one (RAG on, local planner with Groq
failover). Details, precedence, the behaviour matrix and the runbook:
[`services/juris-api/docs/configuration.md`](../../services/juris-api/docs/configuration.md).

| Setting | Env bootstrap | Default | Effect |
| ------- | ------------- | ------- | ------ |
| `rag.enabled` | `RAG_ENABLED` | `true` | `false`: no retrieval, reranker or embedding model; answers are general information (`answer_basis` `general_knowledge`; the web shows a label) |
| `routing.provider` | `ROUTING_LLM_PROVIDER` | `default` | `local`: planning on the local Ollama model only; `503 PLANNING_LOCAL_MODEL_UNAVAILABLE` if it fails |
| `routing.local_fallback_to_remote` | `LOCAL_ROUTING_FALLBACK_TO_REMOTE` | `false` | `true`: local routing may fall back to the remote planner |
| `llm.local.*`, `planner.timeout_s`, `rag.*` | see the doc | | applied on the next request |

- Values stored in the database win over env vars, which win over code defaults; `RUNTIME_SETTINGS_LOCKED` pins keys to their env value.
- `GET /api/v1/capabilities` tells the web client what this deployment can do; RAG-dependent UI is hidden when RAG is off.
- `make server-run-profile PROFILE=rag-off-local-routing` starts the API with an example profile's bootstrap values; `make test-rag-off` runs the test suite in the RAG-off configuration (CI runs both).

### Verification

| Area               | Status |
| ------------------ | ------ |
| Compliance logging | Real, DB-trigger-enforced immutability on `compliance_log` — verified by e2e tests against a real Postgres instance |
| Streaming          | `POST /chat/stream` is covered by end-to-end tests |
| Test suite         | 2,257 backend + 118 `juris_rag` unit tests and 108 smoke tests passing (2026-12-08) · coverage via Codecov in CI |

CI workflows: [`.github/workflows/`](../../.github/workflows/); the release process: [`docs/runbooks/release-process.md`](../runbooks/release-process.md), and the checklist for cutting one: [`docs/RELEASING.md`](../RELEASING.md). Test commands are in section 12 below.

### README screenshots

The images in the root README live in `docs/images/readme/`. `make readme-screenshots` regenerates them from a production build with a mocked backend and fictional data (`clients/web/tests/readme/`); see [`clients/web/README.md`](../../clients/web/README.md#readme-screenshots-testsreadme).

---

## 1. Prerequisites

Before starting, make sure the following are installed:

- Docker / Docker Compose
- Poetry
- Python
- AWS CLI
- pipx (the Makefile runs a pinned AWS SAM CLI through it; `aws-sam-cli` is not in the project venv)
- Make
- Git

For local development, Floci is required.

---

# 2. Environment Detection

The Makefile automatically determines the environment:

| Environment | Meaning                                     |
| ----------- | ------------------------------------------- |
| `dev`       | Local development using Docker + Floci      |
| `snd`       | Shared AWS environment                      |

Detection is based on Floci health:

```text
Floci running      → MODE=dev
Floci not running  → MODE=snd
```

You can always override the detected mode:

```bash
make <target> MODE=dev
make <target> MODE=snd
```

> **Be careful with `MODE=snd` because it targets real AWS resources.**

---

# 3. Check the Active Environment

Before running deployment or infrastructure commands:

```bash
make env-info
```

This shows the resolved configuration, including:

- environment
- mode
- API service name
- CloudFormation stack
- template
- AWS region
- Floci status
- S3 bucket

Example (the Makefile's own output still prints the historical `LocalStack` label — see the note in the introduction above):

```text
ENV             dev
MODE            dev
REGION          us-east-1
LocalStack      yes
```

You can also see all available commands:

```bash
make help
```

---

# 4. First-Time Setup

Run:

```bash
make bootstrap
```

This executes:

```text
services/juris-api/scripts/bash/bootstrap.sh
```

and prepares the development environment.

Install or synchronize Python dependencies with:

```bash
make poetry-install
```

If you want to validate the Poetry configuration:

```bash
make poetry-check
```

---

# 5. Configure Environment Variables

Juris-AI uses `services/juris-api/.env` for local configuration.

Typical external services include:

- Groq
- Brave Search
- LangSmith
- PostgreSQL
- OpenTelemetry

Do not commit `services/juris-api/.env`.

Use `.env.example` as the safe template.

For service-specific setup instructions, see:

```text
docs/
└── setup/
    ├── groq.md
    ├── brave.md
    └── langsmith.md
```

---

# 6. Local Development

Use `MODE=dev`.

Local development uses:

- Docker
- PostgreSQL
- Redis
- Floci
- AWS SAM
- OpenTelemetry Collector
- Prometheus
- Grafana
- Tempo, when included in the infrastructure Compose configuration

No real AWS resources are intended for the local workflow.

---

## 6.1 Start the Application

Install and start the stacks with `setup.sh`, then run the Makefile's post-install steps:

```bash
./setup.sh --install --mode dev   # server, dependencies, observability, development
make dev                           # DB role, Ollama model, migrations, local SAM deploy
```

Check the application containers:

```bash
make docker-ps MODE=dev
```

Follow application logs:

```bash
make docker-app-logs MODE=dev
```

Open a shell inside the API container:

```bash
make docker-exec-app MODE=dev
```

---

# 7. Observability Infrastructure

Observability has an independent lifecycle from the application, owned by `setup.sh`.

Start, or recreate and pull current images:

```bash
./setup.sh --install --bundle observability
./setup.sh --reinstall --bundle observability
```

Stop, keeping data: `./setup.sh --cleanup --bundle observability`.

Remove, including data: `./setup.sh --uninstall --bundle observability` — destructive: also deletes the Prometheus, Tempo and Grafana data volumes, and asks for confirmation.

Check:

```bash
make infra-ps MODE=dev
```

View logs:

```bash
make infra-logs MODE=dev
```

The observability stack contains:

```text
OpenTelemetry Collector
Prometheus
Grafana
```

If Tempo is included in `docker/observability/docker-compose.yml`, it should be managed alongside the observability stack.

---

# 8. Database Migrations

## Local DB role separation (one-time per Postgres volume)

The app connects as a restricted, non-superuser role (`APP_DB_USER`)
distinct from the admin/migration role (`DB_USER`) that owns the
schema. A **fresh** Postgres container/volume creates this role
automatically on first boot
(`docker/dependencies/init/postgres/01-create-app-role.sh`, a
`docker-entrypoint-initdb.d` hook). That hook only ever runs against
an empty volume, though — if your local Postgres volume predates this
role split (or you're not sure), run:

```bash
make db-setup-role
```

Safe to re-run any time (idempotent — creates the role if missing,
re-syncs its password to `.env` if it already exists). Run this
**before** `make alembic-upgrade` below: one migration
(`dd110a14caf1_restrict_compliance_log_to_insert_.py`) restricts this
role's access to a specific table and requires the role to already
exist, or it errors.

Local dev only — this does not apply to any cloud/RDS deployment.

To run a quick read-only query as that restricted role:

```bash
make db-query SQL="select count(*) from users"
```

It runs one read-only transaction and refuses psql meta-commands (anything
with a backslash) and transaction or setting control (`BEGIN`, `SET`,
`set_config`, `COPY`, ...). For writes or queries as another role, use
`docker exec juris_ai_postgres psql ...` directly.

## Apply migrations

Apply all pending migrations:

```bash
make alembic-upgrade
```

Check the current migration:

```bash
make alembic-current
```

Show migration history:

```bash
make alembic-history
```

Show migration heads:

```bash
make alembic-heads
```

Create a new autogenerated migration:

```bash
make alembic-revision msg="create users table"
```

It also picks up a changed value list in a CHECK constraint, such as a new
message status (`compare_check_values` in `migrations/env.py`).

Rollback the last migration:

```bash
make alembic-downgrade
```

Stamp a database revision:

```bash
make alembic-stamp rev=head
```

---

# 9. Floci

Floci is automatically detected by the Makefile.

Check:

```bash
make env-info
```

You should see (still labeled `LocalStack` in the Makefile's own output — see the note in the introduction):

```text
MODE        dev
LocalStack  yes
```

List S3 buckets:

```bash
make ls-s3
```

List API Gateway APIs:

```bash
make ls-api-id
```

List API keys:

```bash
make ls-api-key
```

List APIs and keys together:

```bash
make ls-api
```

List all supported Floci resources:

```bash
make ls-resources
```

List objects in the configured S3 bucket:

```bash
make ls-s3-objects
```

To specify a different bucket:

```bash
make ls-s3-objects S3_BUCKET=<bucket-name>
```

These resource inspection commands require development mode.

---

# 10. Build and Deploy the Application

Two infrastructure-as-code paths exist side by side. **SAM/CloudFormation
is the original path and still works.** **Terraform
(`iac/terraform/`) is the newer, multi-cloud-oriented path** — AWS
is fully built and parity-tested against it; GCP/Azure exist only as
interface-contract stubs (`iac/terraform/modules/*/{gcp,azure}/README.md`),
not working code. Prefer Terraform for new infrastructure work; SAM
remains available and is not scheduled for removal yet.

## SAM / CloudFormation (existing)

### Build

```bash
make cf-build MODE=dev
```

The Makefile exports the main Poetry dependencies and runs SAM build.

### Deploy locally

```bash
make cf-deploy MODE=dev
```

This builds the application and deploys the selected CloudFormation stack.

### Check stack status

```bash
make cf-status MODE=dev
```

### View CloudFormation events

```bash
make cf-logs MODE=dev
```

## Terraform (new)

### Initialize

```bash
make iac-init
```

Run once per checkout, and again any time a module is added.

### Plan

```bash
make iac-plan PROVIDER=aws
```

### Deploy locally

```bash
make iac-apply PROVIDER=aws
```

Applies all four Phase 1 modules (`secrets`, `api-gateway`, `storage`,
`observability`) against Floci, using `iac/terraform/dev.floci.tfvars`.

### Show outputs

```bash
make iac-output
```

### Destroy

```bash
make iac-destroy PROVIDER=aws
```

> **Do not run `make iac-apply` a second time against an
> already-applied Floci stack expecting a clean incremental update.**
> Against Floci, always `make iac-destroy` before re-applying: the
> emulator doesn't support in-place updates of an existing API Gateway
> integration. Real AWS deploys are unaffected.

`PROVIDER` only accepts `aws` today — anything else fails fast with a
clear message from the Terraform configuration's own variable
validation, not a Makefile guard.

---

# 11. Shared AWS / SND Environment

Use `MODE=snd` when working with the shared AWS environment.

Before using it, configure AWS credentials:

```bash
aws configure
```

Verify the active AWS identity:

```bash
aws sts get-caller-identity
```

Then explicitly use:

```bash
make cf-build MODE=snd
make cf-deploy MODE=snd
```

Check the stack:

```bash
make cf-status MODE=snd
```

View stack events:

```bash
make cf-logs MODE=snd
```

> The Makefile includes a confirmation guard for SND operations. Review the target and environment carefully before continuing.

---

# 12. Testing

Run the complete test suite:

```bash
make test
```

Run unit tests:

```bash
make test-unit
```

Run a specific unit-test package:

```bash
make test-unit TARGET=services
```

Run a sub-package:

```bash
make test-unit TARGET=services/chat
```

Run a specific test file:

```bash
make test-unit TARGET=tests/unit/services/test_user.py
```

You can also provide a path that already exists:

```bash
make test-unit TARGET=services/test_user.py
```

Run a single test:

```bash
make test-path   TARGET="tests/unit/services/test_user.py::test_create_user"
```

Run end-to-end tests:

```bash
make test-e2e
```

Smoke and E2E tests need the Postgres and Redis containers running
(`./setup.sh --install --dependency postgres --dependency redis`). They run
on the host, so `make` points them at `localhost` (the containers' published
ports) instead of the compose hostnames in `services/juris-api/.env` (`postgres`,
`redis`, `ollama`, `otel-collector`), which only resolve inside the compose
network: `DB_HOST`, `REDIS_HOST`, `LLM_LOCAL_BASE_URL` and
`OTEL_EXPORTER_OTLP_ENDPOINT` are all overridden (`TEST_ENV` in the
Makefile). If your services are somewhere else, set `TEST_SERVICES_HOST`,
e.g. `make test-e2e TEST_SERVICES_HOST=db.local`. Running `pytest` directly
(without `make`) needs the same four variables, so prefer the make targets.

For ad-hoc `aws`, `terraform` or `sam` commands against Floci, load the
dummy credentials and endpoint with `eval "$(make -s floci-env)"`.

`make test-e2e` leaves out the tests marked `timing` (today
`tests/e2e/test_planner_timeout.py`): they assert wall-clock bounds and fail
when something else loads the machine (a Playwright run, a Docker build). Run
them on their own, with nothing else running:

```bash
make test-timing
```

CI runs them in a separate step after the other e2e tests. Mark any new test
with a wall-clock assertion `@pytest.mark.timing`.

Run a specific E2E target:

```bash
make test-e2e TARGET=chat
```

Run tests with coverage:

```bash
make test-cov
```

Re-run only previously failed tests:

```bash
make test-failed
```

Watch unit tests:

```bash
make test-watch
```

Run tests by keyword directly through Poetry when needed:

```bash
poetry run pytest tests/unit -k create_user -v
```

---

# 13. Code Quality

Run Ruff linting:

```bash
make lint
```

Format the project:

```bash
make format
```

Run mypy:

```bash
make type-check
```

Check the layer-boundary import contracts (import-linter, configured under
`[tool.importlinter]` in `services/juris-api/pyproject.toml`: `core` imports no other
layer, and `api.v1` routes don't import `agentic` directly):

```bash
make lint-imports
```

Run pre-commit hooks:

```bash
make pre-commit
```

Install the Git hooks (`make bootstrap` also does this):

```bash
make install-hooks
# equivalent to:
# pre-commit install --hook-type pre-commit --hook-type pre-push
```

The pre-push hook runs `make type-check` (mypy over `services/juris-api/src` and
`services/juris-api/scripts`, the same command CI runs), so a push with type errors is
refused. For an emergency push, `git push --no-verify` skips it; CI still
runs the same check.

Run the complete CI workflow:

```bash
make ci
```

The current CI target runs:

```text
lint
  ↓
lint-imports
  ↓
type-check
  ↓
tests
```

## Release pipeline

Image publishing, rc tags and GitHub releases are **temporarily disabled**
(JA-100). These jobs run only when the repo variable
`ENABLE_RELEASE_PIPELINE` is `true`:

- `ci.yml`: `publish-image` (build, Trivy gate, push, sign),
  `rc-tag`, `promote`, `release`
- `cut-release.yaml`: `cut-release`

While the variable is unset they're skipped. Tests, lint, type check,
coverage, CodeQL and Smoke + E2E still run as before, and none of the
skipped jobs is a required check on `develop` or `main`.

```bash
gh variable set ENABLE_RELEASE_PIPELINE --body true    # re-enable
gh variable delete ENABLE_RELEASE_PIPELINE             # disable again
gh variable list                                       # check the current value
```

A one-off manual run while it's disabled: dispatch the workflow with
`force` set to true. For example, to build and scan develop without
pushing (`dry_run` defaults to true):

```bash
gh workflow run ci.yml --ref develop -f force=true
```

---

# 14. Poetry

Install dependencies:

```bash
make poetry-install
```

Update dependencies:

```bash
make poetry-update
```

Regenerate the lock file:

```bash
make poetry-lock
```

Validate the project:

```bash
make poetry-check
```

Show the dependency tree:

```bash
make poetry-show
```

Activate the Poetry environment:

```bash
make poetry-activate
```

Export main dependencies:

```bash
make poetry-export
```

The exported requirements file is:

```text
src/requirements.txt
```

---

# 15. Complete Local Development Workflow

For a normal development session:

## Step 1 — Check environment

```bash
make env-info
```

## Step 2 — Install / start the stacks

```bash
./setup.sh --install --mode dev
```

Starts the server, PostgreSQL/Redis/Floci, observability, and the Ollama/SearXNG stacks. Anything already running is left unchanged.

## Step 3 — Set up local DB role separation

```bash
make db-setup-role
```

Idempotent — safe on every session, but only strictly needed once per
Postgres volume (see section 8 above for why). Must come before Step 5.

## Step 4 — Set up the local Ollama model

```bash
make llm-pull
```

Idempotent — checks `ollama list` inside the container first and
skips the (multi-GB) pull if the configured model (`LLM_LOCAL_MODEL`
in `.env`, default `qwen3:8b`) is already present. Only wired into
explicit setup flows like this one and `make dev`/`make
restart-hard`, never into a plain `docker compose up`, so a routine
restart never blocks on a multi-GB download. `setup.sh` starts Ollama
but does not pull the model. See `services/juris-api/scripts/bash/pull_ollama_models.sh`.

## Step 5 — Apply database migrations

```bash
make alembic-upgrade
```

## Step 6 — Check containers

```bash
make docker-ps MODE=dev
make infra-ps MODE=dev
```

## Step 7 — Check application logs

```bash
make docker-app-logs MODE=dev
```

## Step 8 — Run tests

```bash
make test-unit
```

## Step 9 — Run quality checks

```bash
make lint
make type-check
```

---

# 16. One-Command Post-Install Steps

The Makefile also provides:

```bash
make dev
```

This runs the Makefile-native steps of the local development workflow. **Install and start the stacks first** with `./setup.sh --install --mode dev` — `make dev` does not start Docker services itself.

```text
Local DB role separation setup (idempotent)
        ↓
Local Ollama model pull (idempotent)
        ↓
Database migrations
        ↓
SAM build/deployment
```

To redo those steps from a clean SAM state, use:

```bash
make restart-hard MODE=dev
```

This cleans SAM artifacts and reruns `db-setup-role`, `llm-pull`, `alembic-upgrade` and `cf-deploy`. To recreate the Docker stacks first, run `./setup.sh --reinstall --mode dev`.

---

# 17. Application-Specific Development Targets

The Makefile also provides smaller development workflows:

Build the development SAM application:

```bash
make dev-build
```

Deploy the development SAM stack:

```bash
make dev-deploy
```

Post-install development steps (run `./setup.sh --install --mode dev` first):

```bash
make dev
```

---

# 18. Cleanup

Stop or remove Docker stacks with `setup.sh`:

```bash
./setup.sh --cleanup --bundle <bundle>     # stop and remove containers, keep data
./setup.sh --uninstall --bundle <bundle>   # also remove persistent data (destructive, asks to confirm)
```

`<bundle>` is `server`, `dependencies`, `observability`, `development` or `clients`; use `--dependency postgres|redis|floci` to target one dependency. See `./setup.sh --help`.

Clean SAM build artifacts:

```bash
make clean-local
```

To redo the post-install steps from a clean SAM state:

```bash
make restart-hard MODE=dev
```

> `setup.sh --uninstall` is destructive. Use it when you intentionally want to remove local Docker state and its data.

---

# 19. Troubleshooting

## Floci is not detected

Check:

```bash
make env-info
```

If you intended to use Floci, make sure it is running.

You can explicitly force development mode:

```bash
make ls-s3 MODE=dev
```

The Makefile will warn if Floci is not healthy. To start Floci: `./setup.sh --install --dependency floci`.

---

## PostgreSQL database files are incompatible

If PostgreSQL reports a version/storage incompatibility, reset the local Postgres state (destructive: deletes the local Postgres data, asks to confirm):

```bash
./setup.sh --uninstall --dependency postgres
```

If necessary:

```bash
docker volume prune -f
```

---

## App fails to connect to Postgres / "password authentication failed" for APP_DB_USER

Your Postgres volume predates local DB role separation, so
`APP_DB_USER` (e.g. `juris_ai_app`) was never created —
`docker-entrypoint-initdb.d` only runs against a brand-new, empty
volume, never an existing one. Run:

```bash
make db-setup-role
```

then restart the `api` container so it picks up the (possibly new)
`.env` values:

```bash
docker compose -f docker/server/docker-compose.yml up -d --force-recreate --no-deps api
```

See section 8 above for the full explanation.

Then restart:

```bash
./setup.sh --install --dependency postgres
./setup.sh --reinstall --bundle server
```

Apply migrations:

```bash
make alembic-upgrade
```

> `docker volume prune -f` affects unused Docker volumes on the machine, so use it carefully.

---

## Port Already Allocated

Find the process using a port:

```bash
sudo lsof -i :8001
```

Or inspect Docker containers:

```bash
docker ps
```

Stop the conflicting process/container before restarting Juris-AI.

---

## AWS Credentials Not Found

Configure AWS credentials:

```bash
aws configure
```

Verify:

```bash
aws sts get-caller-identity
```

For local development, use:

```bash
MODE=dev
```

so AWS operations are directed toward Floci rather than real AWS.

---

# 20. Full Clean Rebuild

For a complete local rebuild:

```bash
./setup.sh --uninstall --mode dev   # destructive; asks for confirmation
./setup.sh --install --mode dev
make clean-local
make db-setup-role
make llm-pull
make alembic-upgrade
make cf-build MODE=dev
make cf-deploy MODE=dev
```

For most cases, recreate the stacks with `./setup.sh --reinstall --mode dev` and then prefer:

```bash
make restart-hard MODE=dev
```

because it already runs the post-install steps (SAM clean, DB role, model pull, migrations, deploy).

---

# 21. Recommended Daily Commands

Most development work should only require a small subset of the Makefile:

```bash
# Check environment
make env-info

# Start the stacks (skips anything already running)
./setup.sh --install --mode dev

# Apply migrations
make alembic-upgrade

# Run tests
make test-unit

# Check code quality
make lint
make type-check

# View application logs
make docker-app-logs MODE=dev

# View infrastructure logs
make infra-logs MODE=dev
```

---

# 22. Command Reference

| Area          | Target              | Purpose                                |
| ------------- | ------------------- | -------------------------------------- |
| Environment   | `env-info`          | Show resolved environment              |
| Setup         | `bootstrap`         | Run project bootstrap                  |
| Docker        | `docker-build`      | Build application images               |
| Docker        | `docker-ps`         | Show application containers            |
| Docker        | `docker-app-logs`   | Follow application logs                |
| Docker        | `docker-exec-app`   | Open API container shell               |
| Observability | `infra-logs`        | Follow observability logs              |
| Observability | `infra-ps`          | Show observability containers          |
| Database      | `db-setup-role`     | Create restricted runtime DB role      |
| Database      | `db-query`          | Read-only query as the app role        |
| LLM           | `llm-pull`          | Pull the Ollama model                  |
| Database      | `alembic-upgrade`   | Apply migrations                       |
| Database      | `alembic-downgrade` | Roll back migration                    |
| Database      | `alembic-current`   | Show current revision                  |
| Database      | `alembic-history`   | Show migration history                 |
| Database      | `alembic-revision`  | Create migration                       |
| Floci         | `ls-s3`             | List S3 buckets                        |
| Floci         | `ls-api-id`         | List API Gateway APIs                  |
| Floci         | `ls-api-key`        | Show API key                           |
| Floci         | `ls-api`            | List APIs and keys                     |
| Floci         | `ls-resources`      | List Floci resources                   |
| Floci         | `ls-s3-objects`     | List S3 objects                        |
| Floci         | `floci-env`         | Print Floci AWS env exports            |
| SAM           | `cf-build`          | Build SAM application                  |
| SAM           | `cf-deploy`         | Deploy CloudFormation                  |
| SAM           | `cf-status`         | Show stack status                      |
| SAM           | `cf-logs`           | Show stack events                      |
| Terraform     | `iac-init`          | Initialize Terraform                   |
| Terraform     | `iac-plan`          | Show execution plan                    |
| Terraform     | `iac-apply`         | Apply configuration                    |
| Terraform     | `iac-output`        | Show outputs                           |
| Terraform     | `iac-destroy`       | Destroy managed infrastructure         |
| Tests         | `test`              | Run all tests                          |
| Tests         | `test-unit`         | Run unit tests                         |
| Tests         | `test-e2e`          | Run E2E tests (less `timing`)          |
| Tests         | `test-timing`       | Run the timing E2E tests alone         |
| Tests         | `test-cov`          | Run tests with coverage                |
| Tests         | `test-failed`       | Re-run failed tests                    |
| Tests         | `test-path`         | Run a specific test path               |
| Quality       | `lint`              | Run Ruff                               |
| Quality       | `format`            | Format code                            |
| Quality       | `lint-imports`      | Check import contracts                 |
| Quality       | `type-check`        | Run mypy                               |
| Quality       | `pre-commit`        | Run pre-commit                         |
| Quality       | `ci`                | Run lint, import contracts, type-check, tests |
| Poetry        | `poetry-install`    | Install dependencies                   |
| Poetry        | `poetry-update`     | Update dependencies                    |
| Poetry        | `poetry-lock`       | Regenerate lock                        |
| Poetry        | `poetry-show`       | Show dependency tree                   |
| Poetry        | `poetry-export`     | Export requirements                    |
| Cleanup       | `clean-local`       | Remove SAM build artifacts             |
| Cleanup       | `restart-hard`      | Clean SAM and redo post-install steps  |
| Development   | `dev`               | Post-install steps (DB role, model, migrations, deploy) |

**Not in this table:** installing, starting, stopping, reinstalling, cleaning up and uninstalling the Docker stacks (server, PostgreSQL/Redis/Floci, observability, Ollama/SearXNG). That is [`setup.sh`](../../setup.sh) — run `./setup.sh --help`.

---

# 23. Makefile Help

If you forget a target or its purpose:

```bash
make help
```

The Makefile is the source of truth for available development commands.

When a command changes in the Makefile, update this guide accordingly.
