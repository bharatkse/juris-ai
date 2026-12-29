"""
Runtime dependency containers.

Defines immutable containers used by the runtime composition root to
group shared dependencies during application startup.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from adapters.cache.base import AbstractCache
    from adapters.clients.mcp.registry import MCPServerRegistry
    from adapters.clients.resolver import LLMResolver
    from adapters.clients.search_engine.searxng import SearxngClient
    from adapters.credentials.encrypted_store import EncryptedCredentialStore
    from agentic.execution.executor import Executor
    from agentic.execution.validation.response import ResponseValidator
    from agentic.planning.planner import ExecutionPlanner
    from agentic.registry.protocols import AgentRegistryProtocol, ToolRegistryProtocol
    from agentic.tools.search_engine.content_fetch import ContentFetcher
    from application.authorization.service import AuthorizationService
    from core.embeddings import EmbeddingProviderProtocol
    from wiring.rag_runtime import LazyHybridRetriever, RagRuntime


@dataclass(frozen=True, slots=True)
class ClientContainer:
    llm_resolver: LLMResolver
    mcp_registry: MCPServerRegistry
    searxng_client: SearxngClient
    content_fetcher: ContentFetcher
    # Follows rag.enabled (wiring/rag_runtime.py): builds the pipeline on
    # first use, refuses while RAG is off. Never reconstruct per request.
    hybrid_retriever: LazyHybridRetriever
    # The same pipeline's embedding provider, for consumers that need raw
    # text similarity (the answer evaluator, user memory).
    embedding_provider: EmbeddingProviderProtocol
    # Shared LLM-judge/embedding memoization cache (wiring/factories/
    # cache.py) — one instance for the whole process, threaded into
    # build_rag_pipeline() (already applied to embedding_provider
    # above) and build_faithfulness_backend() (factories/executor.py).
    cache: AbstractCache
    rag_runtime: RagRuntime
    # Provider API keys (stored over env), read by the hosted LLM clients on
    # every call and written by the admin API (LLMCredentialService).
    credential_store: EncryptedCredentialStore


@dataclass(frozen=True, slots=True)
class RegistryContainer:
    agent_registry: AgentRegistryProtocol
    tool_registry: ToolRegistryProtocol


@dataclass(frozen=True, slots=True)
class RuntimeContainer:
    planner: ExecutionPlanner
    executor: Executor
    validator: ResponseValidator
    authorization: AuthorizationService
