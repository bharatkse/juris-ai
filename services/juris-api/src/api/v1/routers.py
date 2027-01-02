"""
Aggregates all v1 routers and mounts them under a single APIRouter.
main.py imports only `api_router` from here.

Route summary
-------------

"""

from __future__ import annotations

from fastapi import APIRouter

from api.v1.endpoints import (
    approval,
    auth,
    capabilities,
    chat,
    connections,
    conversations,
    health,
    jwks,
    llm_settings,
    mcp_audit,
    memory,
    send_switches,
    system_settings,
    token_usage,
    user_llm_settings,
    users,
)

api_router = APIRouter(prefix="/api/v1")

# Order matters for OpenAPI grouping — health first, then domain routes
api_router.include_router(health.router)
api_router.include_router(jwks.router)
api_router.include_router(auth.router)
api_router.include_router(users.router)
# api_router.include_router(auth.router)
api_router.include_router(conversations.router)
api_router.include_router(chat.router)
api_router.include_router(memory.router)
api_router.include_router(approval.router)
api_router.include_router(capabilities.router)
api_router.include_router(llm_settings.router)
api_router.include_router(mcp_audit.router)
api_router.include_router(send_switches.router)
api_router.include_router(connections.router)
api_router.include_router(system_settings.router)
api_router.include_router(token_usage.router)
api_router.include_router(user_llm_settings.router)
