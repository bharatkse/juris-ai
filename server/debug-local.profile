# Temporary debug profile: RAG off, planning on the local Ollama model only.
# Flags only, no secrets. Read by `make server-run-debug` (as an extra
# env_file for the API container, docker/server/docker-compose.debug-local.yml)
# and `make test-debug-mode`. Revert: `make server-run`, which starts the API
# without this file. Every value here is documented in server/env.example.
RAG_ENABLED=false
ROUTING_LLM_PROVIDER=local
LOCAL_ROUTING_FALLBACK_TO_REMOTE=false
# qwen3:8b plans on a CPU-only host take longer than the normal 8-45 s
# planner limit (measured 2026-12-05: still running at 45 s). The request
# deadline (300 s) still bounds the whole turn.
PLANNER_TIMEOUT_S=180
