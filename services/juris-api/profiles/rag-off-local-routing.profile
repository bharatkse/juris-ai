# Example feature profile: no RAG, planning on the local Ollama model only.
# Flags only, no secrets. Start the API with it:
#   make server-run-profile PROFILE=rag-off-local-routing
# These are bootstrap values: an admin can still change each key at runtime
# (System settings / admin settings API) unless it is listed in
# RUNTIME_SETTINGS_LOCKED. Every variable is documented in services/juris-api/env.example.
RAG_ENABLED=false
ROUTING_LLM_PROVIDER=local
LOCAL_ROUTING_FALLBACK_TO_REMOTE=false
# qwen3:8b plans on a CPU-only host take 25-130 s (measured 2026-12-05);
# the request deadline (300 s) still bounds the whole turn.
PLANNER_TIMEOUT_S=180
