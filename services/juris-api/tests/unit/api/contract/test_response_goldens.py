"""
Byte-for-byte response goldens: one case per /api/v1 route, two for the
conversation delete (63).

Each case calls the real app (router, dependencies, middleware, exception
handlers) with its services replaced by fixed fixtures and every volatile
value frozen (metadata timestamp, request context, app name/version), then
compares the status, content type and raw body with
``goldens/<case>.json``.

The goldens were recorded from the code *before* the routes declared
response models, so typing the routes for OpenAPI must not change a single
byte on the wire. Do not regenerate them. The one intended change is listed
in ``INTENDED_CHANGES``, with its reason.

Recording: ``RECORD_API_GOLDENS=1`` writes a golden only where none exists;
it never overwrites one (delete the file first, deliberately).

Every body is also validated against the response schema the route
publishes in OpenAPI (``app.openapi()``, i.e. what ``make openapi-dump``
hands the web client), so the spec and the bytes are checked against each
other: JSON bodies whole, SSE bodies one ``data:`` line at a time. A route
that publishes no schema for its status fails, except a body-less 204.
"""

from __future__ import annotations

import dataclasses
import json
import os
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient
from jsonschema import Draft202012Validator

from adapters.clients.llm.local import OllamaProbeResult
from adapters.persistence.sqlalchemy.repositories.llm_call_token_usage import QueryTokenUsage
from agentic.orchestration.schemas.response import (
    Citation,
    OrchestratorStreamChunk,
    ResponseTokenUsage,
    Source,
)
from api.dependencies.approval import get_approval_draft_service, get_approval_lifecycle_service
from api.dependencies.auth import get_authentication_service, get_current_user
from api.dependencies.authorization import bind_library_acl, require_generate
from api.dependencies.chat import get_chat_service, get_message_service
from api.dependencies.context import get_request_context
from api.dependencies.conversation import get_conversation_service
from api.dependencies.hitl_resume import (
    get_hitl_resume_service,
    get_send_confirmation_service,
)
from api.dependencies.mcp_gateway import (
    get_connections,
    get_gateway_jwks,
    get_mcp_audit_service,
    get_send_switches_service,
    require_audit_reader,
    require_sender,
    require_sends_manager,
)
from api.dependencies.rate_limit import enforce_usage_limits
from api.dependencies.system_settings import (
    get_capabilities_service,
    get_llm_models_service,
    get_system_settings_service,
    get_user_llm_settings_service,
    require_settings_admin,
)
from api.dependencies.token_usage import (
    get_token_quota_reset_service,
    get_token_usage_report_service,
)
from api.dependencies.user import get_user_service
from api.dependencies.user_memory import get_user_memory_service
from application.services.auth import TokenPair
from application.services.capabilities import Capabilities
from application.services.conversation_deletion import UnconfirmedSend
from application.services.hitl_resume import HitlResumeResult
from application.services.llm_credentials import KeyTestResult, ProviderView, TransportKeyView
from application.services.llm_models import (
    DefaultsView,
    DefaultView,
    ProviderModelsView,
    ProviderModelView,
)
from application.services.system_settings import SettingView
from application.services.token_quota_reset import QuotaWindowReset
from application.services.token_usage_report import MyTokenUsage, UserTokenTotal
from application.services.user_llm_settings import (
    ModelInfo,
    PickableModel,
    UserLLMSettingsView,
    UserProviderView,
    UserRoleView,
)
from config.llm_providers import default_llm_providers
from config.settings import get_settings
from core.credentials import ProviderKeyStatus
from core.dto.approval import ApprovalDraftDTO, SendRouteDTO
from core.dto.clients.connection import (
    ConnectionDTO,
    ConnectionStatusDTO,
    QuestionDTO,
    StartedSignInDTO,
)
from core.dto.clients.mcp_audit import AuditedCall, AuditedCallPage, AuditOpening, OpenedCall
from core.dto.clients.send_switches import SendSwitchDTO, SendSwitchesDTO
from core.enums import (
    ApprovalStatusEnum,
    HitlResumeStatusEnum,
    MessageRoleEnum,
    SendOutcomeEnum,
    UserMemoryKindEnum,
    UserMemoryStatusEnum,
)
from core.llm_models import (
    LATEST_MODEL,
    CatalogModel,
    KeyStatusEnum,
    ModelCheckErrorEnum,
    ModelStatusEnum,
)
from core.llm_roles import (
    EffectiveRole,
    LLMRoleConfig,
    RoleFallbackEnum,
    RoleSourceEnum,
)
from core.quota import QuotaStatus, QuotaWindowStatus
from core.request_context import RequestContext
from main import app

GOLDENS = Path(__file__).parent / "goldens"
RECORD = os.environ.get("RECORD_API_GOLDENS") == "1"

# Cases whose bytes changed on purpose after the goldens were recorded.
INTENDED_CHANGES: dict[str, str] = {
    # feature/JA-125: the stream opens with a `progress` event (phase
    # planning, elapsed_ms 0: sent before any await), whatever
    # chat.provisional_stream is, so proxies and the client see activity
    # within 2 s. Additive: clients ignore unknown events.
    "chat_stream": "progress event first",
    # feature/JA-117: the 204 sent a JSON envelope as its body, which HTTP
    # forbids for 204. Nothing read it (web apiFetch returns undefined on
    # any 204; tests checked the status only). Re-recorded: no body, no
    # content type.
    "conversations_archive": "204 must carry no body",
    # feature/JA-121: answer_provider reports the llm.query role's provider
    # (local | groq | xai) instead of the constant "default".
    # feature/JA-122: llm_user_overrides added (additive), so the web client
    # shows a user's model settings only while an admin allows them. Keys are
    # one shared key per provider (no user keys), so there is no key flag.
    # MSG-7: conversation_purge_days added (additive): what the delete dialog
    # may promise.
    "capabilities": (
        "answer_provider is the query role's provider; llm_user_overrides and "
        "conversation_purge_days added"
    ),
    # MCP gateway: what happened to the approved message, apart from whether
    # the conversation went on, and whether a retry is possible (additive).
    # Sending from the user's own Gmail: whether an unsent message can be
    # reviewed again, and the account it goes out from (additive).
    "approvals_decide": "send_outcome, can_retry, can_renew and from_own_account added",
    "approvals_resume": "send_outcome, can_retry, can_renew and from_own_account added",
    # feature/JA-121: each call records which key it used (global | env).
    "admin_usage_query": "calls[].key_source added",
    # feature/JA-122: Settings -> Models picks a provider, then one of its
    # models: the models grouped per provider (newest first), the providers
    # and whether each can be picked, the pick as {provider, model,
    # model_id} (was picked_model_id), and overrides_enabled (the GET
    # answers while picks are off, with the defaults only).
    # feature/JA-122: each provider's key row shows its ready count and the
    # models that aren't ready (additive).
    # feature/JA-126 (Anthropic): additive. Providers carry key_entry (false:
    # the key is server-side only); an effective/picked model its
    # reasoning_effort; /me/settings/llm the providers' unavailable_reason
    # and key_entry, and each model's selectable, context window, prices
    # and the reasoning efforts it takes. The fixture adds Anthropic.
    # feature/JA-127 (provider spec): additive. Providers carry hint, key_env
    # and supports_latest, models their label and roles (and, for users,
    # supports_structured_output, reasoning, max_output_tokens), so the web
    # client names no provider or model itself.
    "llm_providers": "ready_count, unavailable (JA-122); key_entry (JA-126); labels, roles (JA-127)",
    "llm_provider_sync": "ready_count, unavailable (JA-122); key_entry (JA-126); labels, roles (JA-127)",
    "llm_model_check": "ready_count, unavailable (JA-122); key_entry (JA-126); labels, roles (JA-127)",
    "llm_key_put": "ready_count, unavailable (JA-122); key_entry (JA-126); labels, roles (JA-127)",
    "llm_key_delete": "ready_count, unavailable (JA-122); key_entry (JA-126); labels, roles (JA-127)",
    "llm_defaults_get": "effective.reasoning_effort added",
    "llm_default_put": "effective.reasoning_effort added",
    "me_llm_get": "models_by_provider, providers, picked, overrides_enabled (JA-122); "
    "reasoning efforts, model info, provider availability, Anthropic (JA-126); "
    "labels, roles, hint (JA-127)",
    "me_llm_role_put": "models_by_provider, providers, picked, overrides_enabled (JA-122); "
    "reasoning efforts, model info, provider availability, Anthropic (JA-126); "
    "labels, roles, hint (JA-127)",
}

FROZEN = datetime(2026, 1, 2, 3, 4, 5, 678901, tzinfo=UTC)
LATER = datetime(2026, 1, 3, 4, 5, 6, tzinfo=UTC)

USER_ID = "user_" + "1" * 32
CONV_ID = "conv_" + "2" * 32
USER_MSG_ID = "msg_" + "3" * 32
ASSISTANT_MSG_ID = "msg_" + "4" * 32
MEMORY_ID = "umem_" + "5" * 32
APPROVAL_ID = "appr_" + "6" * 32
ACTION_ID = "actn_" + "7" * 32
REQUEST_ID = "req-golden-0001"


# ----------------------------------------------------------------------
# fixtures: fixed domain objects
# ----------------------------------------------------------------------


def _user(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "id": USER_ID,
        "email": "golden@example.com",
        "first_name": "Golden",
        "last_name": None,
        "gender": None,
        "phone_number": None,
        "date_of_birth": None,
        "created_at": FROZEN,
        "updated_at": LATER,
        "is_active": True,
        "memory_enabled": True,
        "memory_consent_updated_at": FROZEN,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _conversation(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "id": CONV_ID,
        "user_id": USER_ID,
        "title": "Article 21 question",
        "is_active": True,
        "memory_disabled": False,
        "created_at": FROZEN,
        "updated_at": LATER,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _message(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "id": USER_MSG_ID,
        "conversation_id": CONV_ID,
        "parent_message_id": None,
        "role": MessageRoleEnum.USER,
        "status": "complete",
        "error_code": None,
        "content": "What does Article 21 protect?",
        "message_metadata": {},
        "citations": None,
        "created_at": FROZEN,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _assistant_message() -> SimpleNamespace:
    return _message(
        id=ASSISTANT_MSG_ID,
        parent_message_id=USER_MSG_ID,
        role=MessageRoleEnum.ASSISTANT,
        content="Article 21 protects life and personal liberty.",
        message_metadata={"agents": ["legal"], "workflow": "legal_research"},
        citations={
            "citations": [
                {
                    "title": "Constitution of India",
                    "source": "constitution.pdf",
                    "reference": "Article 21",
                    "page": 12,
                    "snippet": "No person shall be deprived...",
                },
            ],
            "sources": [{"title": "Constitution of India", "uri": None, "type": "pdf"}],
        },
        created_at=LATER,
    )


def _memory() -> SimpleNamespace:
    return SimpleNamespace(
        id=MEMORY_ID,
        kind=UserMemoryKindEnum.PREFERENCE,
        content="Prefers short answers.",
        status=UserMemoryStatusEnum.ACTIVE,
        confidence=0.9,
        source_conversation_id=CONV_ID,
        last_used_at=LATER,
        expires_at=None,
        created_at=FROZEN,
    )


def _approval(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "approval_id": APPROVAL_ID,
        "agent_action_id": ACTION_ID,
        "requested_by": USER_ID,
        "status": ApprovalStatusEnum.APPROVED,
        "created_at": FROZEN,
        "expires_at": LATER,
        "decision_type": "approve",
        "decided_at": FROZEN,
        "edited_payload": None,
        "resume_status": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _setting(**overrides: Any) -> SettingView:
    values: dict[str, Any] = {
        "key": "rag.enabled",
        "value": True,
        "default_value": True,
        "value_type": "bool",
        "description": "Use retrieval-augmented generation.",
        "source": "db",
        "requires_restart": False,
        "locked": False,
        "version": 3,
        "is_secret": False,
        "choices": (),
        "minimum": None,
        "maximum": None,
        "updated_by": USER_ID,
        "updated_at": FROZEN,
    }
    values.update(overrides)
    return SettingView(**values)


def _token_pair() -> TokenPair:
    return TokenPair(
        access_token="access.jwt.golden",
        expires_in=3600,
        refresh_token="refresh.jwt.golden",
        refresh_expires_in=604800,
    )


async def _stream_chunks(**_kwargs: Any) -> AsyncIterator[OrchestratorStreamChunk]:
    yield OrchestratorStreamChunk(
        content="",
        metadata={"status": "working", "phase": "planning"},
    )
    yield OrchestratorStreamChunk(
        content="Article 21 protects ",
        metadata={"status": "streaming", "mode": "delta"},
    )
    yield OrchestratorStreamChunk(
        content="Article 21 protects life and personal liberty.",
        event="correction",
        metadata={"status": "corrected", "mode": "snapshot", "reason": "redacted"},
    )
    yield OrchestratorStreamChunk(
        content="",
        is_final=True,
        metadata={
            "status": "complete",
            "citations": [],
            "sources": [],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            "response_metadata": {"agents": ["legal"]},
            "approval": None,
            "conversation_id": CONV_ID,
            "user_message_id": USER_MSG_ID,
            "assistant_message_id": ASSISTANT_MSG_ID,
            "user_event_id": USER_MSG_ID,
            "assistant_event_id": ASSISTANT_MSG_ID,
        },
    )


# ----------------------------------------------------------------------
# cases
# ----------------------------------------------------------------------


@dataclass
class Case:
    name: str
    method: str
    path: str
    route: str
    overrides: Callable[[], dict[Callable[..., Any], Any]] = dict
    kwargs: dict[str, Any] = field(default_factory=dict)


def _conversation_service() -> MagicMock:
    service = MagicMock()
    service.create = AsyncMock(return_value=_conversation())
    service.list = AsyncMock(return_value=([_conversation()], 41))
    service.get_or_raise = AsyncMock(return_value=_conversation())
    service.archive = AsyncMock(return_value=[])
    service.set_memory_disabled = AsyncMock(
        return_value=_conversation(memory_disabled=True),
    )
    return service


def _message_service() -> MagicMock:
    service = MagicMock()
    service.list_page = AsyncMock(
        return_value=([_message(), _assistant_message()], 2),
    )
    return service


def _memory_service() -> MagicMock:
    service = MagicMock()
    service.set_consent = AsyncMock(return_value=_user(memory_enabled=False))
    service.list_memories = AsyncMock(return_value=([_memory()], 1))
    service.get_memory = AsyncMock(return_value=_memory())
    service.delete_memory = AsyncMock(return_value=None)
    service.create_memory = AsyncMock(return_value=(_memory(), True))
    service.edit_memory = AsyncMock(return_value=_memory())
    service.delete_all = AsyncMock(return_value=1)
    return service


def _chat_service() -> MagicMock:
    service = MagicMock()
    service.chat = AsyncMock(
        return_value=SimpleNamespace(
            conversation=_conversation(),
            user_message=_message(),
            assistant_message=_assistant_message(),
            response=SimpleNamespace(
                content="Article 21 protects life and personal liberty.",
                citations=[
                    Citation(
                        title="Constitution of India",
                        source="constitution.pdf",
                        reference="Article 21",
                        page=12,
                    ),
                ],
                sources=[Source(title="Constitution of India", type="pdf")],
                usage=ResponseTokenUsage(
                    provider="groq",
                    model="golden-model",
                    prompt_tokens=10,
                    completion_tokens=5,
                    total_tokens=15,
                    latency_ms=120.5,
                ),
            ),
            usage_warning=None,
        ),
    )
    service.stream_chat = _stream_chunks
    return service


def _auth_service() -> MagicMock:
    service = MagicMock()
    service.authenticate = AsyncMock(return_value=_user())
    service.issue_tokens = AsyncMock(return_value=_token_pair())
    service.rotate_refresh_token = AsyncMock(return_value=_token_pair())
    service.revoke_refresh_token = AsyncMock(return_value=True)
    return service


def _user_service() -> MagicMock:
    service = MagicMock()
    service.create = AsyncMock(return_value=_user(memory_enabled=False))
    service.get_or_raise = AsyncMock(return_value=_user())
    service.update = AsyncMock(return_value=_user(first_name="Changed", gender="other"))
    return service


def _approval_services() -> tuple[MagicMock, MagicMock]:
    lifecycle = MagicMock()
    lifecycle.process = AsyncMock(return_value=_approval())
    lifecycle.get = AsyncMock(return_value=_approval(status=ApprovalStatusEnum.APPROVED))
    lifecycle.renew = AsyncMock(return_value=_approval(status=ApprovalStatusEnum.WAITING))
    resume = MagicMock()
    resume.resume_after_decision = AsyncMock(
        return_value=HitlResumeResult(
            status=HitlResumeStatusEnum.COMPLETED, send_outcome=SendOutcomeEnum.SENT
        )
    )
    resume.retry = AsyncMock(return_value=resume.resume_after_decision.return_value)
    return lifecycle, resume


def _settings_service() -> MagicMock:
    service = MagicMock()
    service.list = MagicMock(
        return_value=[
            _setting(),
            _setting(
                key="routing.provider",
                value="default",
                default_value="default",
                value_type="str",
                description="Planner routing provider.",
                source="default",
                version=0,
                choices=("default", "local"),
                updated_by=None,
                updated_at=None,
            ),
        ],
    )
    service.get = MagicMock(return_value=_setting())
    service.update = AsyncMock(return_value=_setting(value=False, version=4))
    service.reset = AsyncMock(return_value=_setting(source="default", version=5))
    service.test_local_llm = AsyncMock(
        return_value=OllamaProbeResult(
            reachable=True,
            model_available=False,
            latency_ms=42,
            error="model not pulled",
        ),
    )
    return service


def _quota_setting(key: str, value_type: str, value: Any, version: int) -> SettingView:
    return _setting(
        key=key,
        value=value,
        default_value=value,
        value_type=value_type,
        description=f"{key} golden.",
        version=version,
    )


def _quota_settings(version: int) -> tuple[SettingView, SettingView]:
    return (
        _quota_setting(
            "quota.limits",
            "quota_limits",
            {
                "member": {"daily_tokens": 2_000_000, "weekly_tokens": 10_000_000},
                "admin": {"daily_tokens": None, "weekly_tokens": None},
            },
            version,
        ),
        _quota_setting(
            "quota.user_overrides",
            "quota_overrides",
            # weekly overridden to unlimited: on the wire, a row with no limit.
            {USER_ID: {"daily_tokens": 5_000_000, "weekly_tokens": None}},
            version,
        ),
    )


def _quota_admin() -> dict[Callable[..., Any], Any]:
    service = _settings_service()
    service.quota = MagicMock(return_value=_quota_settings(2))
    service.update_quota = AsyncMock(return_value=_quota_settings(3))
    return {
        require_settings_admin: lambda: _user(),
        get_system_settings_service: lambda: service,
    }


def _llm_role(key: str, value: dict[str, Any], version: int) -> SettingView:
    return _setting(
        key=key,
        value=value,
        default_value=value,
        value_type="llm_role",
        description=f"{key} golden.",
        version=version,
    )


def _role_value(provider: str, model: str, **tuning: Any) -> dict[str, Any]:
    return {
        "provider": provider,
        "model": model,
        "temperature": None,
        "max_tokens": None,
        "reasoning_effort": None,
        **tuning,
    }


LOCAL_ROLE = LLMRoleConfig(provider="local", model="qwen3:8b", reasoning_effort="low")
GROK_MODEL_ID = "lpm_" + "8" * 32
GROK_FAST_ID = "lpm_" + "9" * 32
LOCAL_MODEL_ID = "lpm_" + "7" * 32
GROK = CatalogModel(
    id=GROK_MODEL_ID,
    provider="xai",
    model="grok-4.7",
    status=ModelStatusEnum.READY,
    provider_created_at=FROZEN,
)
GROK_FAST = CatalogModel(
    id=GROK_FAST_ID,
    provider="xai",
    model="grok-4.20-0309-non-reasoning",
    status=ModelStatusEnum.FAILED,
)
LOCAL_MODEL = CatalogModel(
    id=LOCAL_MODEL_ID, provider="local", model="qwen3:8b", status=ModelStatusEnum.READY
)
SONNET = CatalogModel(
    id="lpm_" + "a" * 32,
    provider="anthropic",
    model="claude-sonnet-5-6",
    status=ModelStatusEnum.READY,
    provider_created_at=FROZEN,
)
OPUS = CatalogModel(
    id="lpm_" + "b" * 32,
    provider="anthropic",
    model="claude-opus-5-6",
    status=ModelStatusEnum.READY,
    provider_created_at=FROZEN,
)
_CLAUDE_EFFORTS = ("low", "medium", "high", "xhigh", "max")


def _effective(model: CatalogModel, tuning: LLMRoleConfig, **extra: Any) -> EffectiveRole:
    return EffectiveRole(
        config=dataclasses.replace(tuning, provider=model.provider, model=model.model),
        source=extra.pop("source", RoleSourceEnum.GLOBAL),
        model_id=model.id,
        **extra,
    )


def _defaults(version: int) -> DefaultsView:
    query_tuning = LLMRoleConfig(
        provider="xai", model=LATEST_MODEL, temperature=0.2, max_tokens=4096
    )
    return DefaultsView(
        routing=DefaultView(
            setting=_llm_role("llm.routing", _role_value("local", "qwen3:8b"), version),
            effective=_effective(LOCAL_MODEL, LOCAL_ROLE),
        ),
        query=DefaultView(
            setting=_llm_role(
                "llm.query",
                _role_value("xai", LATEST_MODEL, temperature=0.2, max_tokens=4096),
                version,
            ),
            effective=_effective(GROK, query_tuning),
        ),
    )


GOLDEN_JWK = {
    "kty": "EC",
    "crv": "P-256",
    "x": "golden-x",
    "y": "golden-y",
    "kid": "0123456789abcdef",
    "alg": "ECDH-ES+A256GCM",
    "use": "enc",
}


def _provider_view(name: str, key: ProviderKeyStatus | None) -> ProviderView:
    return ProviderView(provider=name, info=default_llm_providers()[name], key=key)


def _xai_key(status: KeyStatusEnum = KeyStatusEnum.READY) -> ProviderKeyStatus:
    return ProviderKeyStatus(
        provider="xai", key_status=status, fingerprint="9xQz", updated_at=FROZEN
    )


def _provider_models(name: str, key: ProviderKeyStatus | None) -> ProviderModelsView:
    models = {
        "local": (ProviderModelView(LOCAL_MODEL, None, FROZEN, False),),
        "groq": (),
        "xai": (
            ProviderModelView(GROK, None, FROZEN, True),
            ProviderModelView(
                GROK_FAST, ModelCheckErrorEnum.STRUCTURED_OUTPUT_UNSUPPORTED.value, FROZEN, False
            ),
        ),
    }[name]
    return ProviderModelsView(
        provider=_provider_view(name, key),
        models=models,
        last_synced_at=FROZEN if name != "groq" else LATER,
        last_sync_error=ModelCheckErrorEnum.RATE_LIMITED.value if name == "groq" else None,
    )


def _llm_admin() -> dict[Callable[..., Any], Any]:
    service = MagicMock()
    service.providers = AsyncMock(
        return_value=[
            _provider_models("local", None),
            _provider_models(
                "groq",
                ProviderKeyStatus(provider="groq", key_status=KeyStatusEnum.READY, from_env=True),
            ),
            _provider_models("xai", _xai_key(KeyStatusEnum.INVALID)),
        ]
    )
    service.refresh_models = AsyncMock(return_value=_provider_models("xai", _xai_key()))
    service.recheck = AsyncMock(return_value=_provider_models("xai", _xai_key()))
    service.transport_key = MagicMock(
        return_value=TransportKeyView(
            kid="0123456789abcdef", alg="ECDH-ES+A256GCM", public_key_jwk=GOLDEN_JWK
        )
    )
    service.set_key = AsyncMock(return_value=_provider_models("xai", _xai_key()))
    service.remove_key = AsyncMock(
        return_value=_provider_models(
            "xai", ProviderKeyStatus(provider="xai", key_status=KeyStatusEnum.NONE)
        )
    )
    service.test_key = AsyncMock(
        return_value=KeyTestResult(
            ok=False, latency_ms=812, error_code=ModelCheckErrorEnum.AUTH_FAILED
        )
    )
    service.defaults = AsyncMock(return_value=_defaults(2))
    service.set_default = AsyncMock(return_value=_defaults(3))
    return {
        require_settings_admin: lambda: _user(),
        get_llm_models_service: lambda: service,
    }


def _user_llm_settings_view(*, picked: bool) -> UserLLMSettingsView:
    answer_tuning = LLMRoleConfig(provider="local", model="qwen3:8b", temperature=0.2)
    default = _effective(GROK, answer_tuning)
    planning = _effective(LOCAL_MODEL, LOCAL_ROLE)
    return UserLLMSettingsView(
        overrides_enabled=True,
        planning=UserRoleView(
            effective=planning, default=planning, default_is_latest=False, picked=None
        ),
        answer=UserRoleView(
            effective=(
                _effective(
                    LOCAL_MODEL,
                    answer_tuning,
                    source=RoleSourceEnum.USER,
                    picked_model_id=LOCAL_MODEL_ID,
                )
                if picked
                else _effective(
                    LOCAL_MODEL,
                    answer_tuning,
                    source=RoleSourceEnum.FALLBACK,
                    picked_model_id=GROK_FAST_ID,
                    fallback_reason=RoleFallbackEnum.MODEL_NOT_READY,
                )
            ),
            default=default,
            default_is_latest=True,
            picked=LOCAL_MODEL if picked else GROK_FAST,
        ),
        providers=(
            UserProviderView(provider="local", label="Local", usable=True),
            UserProviderView(
                provider="groq",
                label="Groq",
                usable=False,
                unavailable_reason=KeyStatusEnum.NONE,
            ),
            UserProviderView(provider="xai", label="Grok (xAI)", usable=True),
            UserProviderView(provider="anthropic", label="Anthropic", usable=True, key_entry=False),
        ),
        models_by_provider={
            "local": (PickableModel(LOCAL_MODEL, False, ModelInfo(context_window=32_768)),),
            "groq": (),
            "xai": (PickableModel(GROK, True),),
            "anthropic": (
                PickableModel(
                    SONNET,
                    True,
                    ModelInfo(
                        context_window=1_000_000,
                        input_price_per_mtok=2.0,
                        output_price_per_mtok=10.0,
                        reasoning_efforts=_CLAUDE_EFFORTS,
                        default_reasoning_effort="low",
                    ),
                ),
                PickableModel(
                    OPUS,
                    False,
                    ModelInfo(
                        context_window=1_000_000,
                        input_price_per_mtok=4.0,
                        output_price_per_mtok=20.0,
                        reasoning_efforts=_CLAUDE_EFFORTS,
                        default_reasoning_effort="low",
                    ),
                    selectable=False,
                ),
            ),
        },
    )


def _llm_me() -> dict[Callable[..., Any], Any]:
    service = MagicMock()
    service.settings = AsyncMock(return_value=_user_llm_settings_view(picked=False))
    service.set_role = AsyncMock(return_value=_user_llm_settings_view(picked=True))
    return _signed_in()() | {get_user_llm_settings_service: lambda: service}


def _token_usage_service() -> MagicMock:
    service = MagicMock()
    service.my_usage = AsyncMock(
        return_value=MyTokenUsage(
            quota=QuotaStatus(
                daily=QuotaWindowStatus(
                    window="daily", used=1_200, limit=2_000_000, resets_at=LATER
                ),
                weekly=QuotaWindowStatus(
                    window="weekly", used=8_400, limit=10_000_000, resets_at=LATER
                ),
            ),
            today_queries=[
                QueryTokenUsage(
                    request_id=REQUEST_ID,
                    conversation_id=CONV_ID,
                    total_tokens=1_500,
                    quota_tokens=1_200,
                    created_at=FROZEN,
                    by_model={"groq/golden-model": 1_200, "local/qwen3:8b": 300},
                ),
            ],
            today_query_count=1,
        ),
    )
    service.users = AsyncMock(
        return_value=(
            FROZEN.date(),
            [
                UserTokenTotal(
                    user_id=USER_ID,
                    email="golden@example.com",
                    role="member",
                    tokens_used=1_200,
                    limit=2_000_000,
                ),
            ],
            41,
        ),
    )
    service.query_calls = AsyncMock(
        return_value=(
            [
                SimpleNamespace(
                    id="lctu_" + "8" * 32,
                    user_id=USER_ID,
                    conversation_id=CONV_ID,
                    request_id=REQUEST_ID,
                    role="query",
                    provider="xai",
                    model="grok-golden",
                    key_source="global",
                    input_tokens=900,
                    output_tokens=200,
                    reasoning_tokens=100,
                    total_tokens=1_200,
                    status="ok",
                    latency_ms=840,
                    created_at=FROZEN,
                ),
            ],
            1,
        ),
    )
    return service


def _token_usage() -> dict[Callable[..., Any], Any]:
    service = _token_usage_service()
    reset = MagicMock()
    reset.reset = AsyncMock(
        return_value=[
            QuotaWindowReset(window="daily", window_start=FROZEN.date(), tokens_cleared=1_200),
            QuotaWindowReset(
                window="weekly", window_start=date(2025, 12, 29), tokens_cleared=8_400
            ),
        ]
    )
    return {
        get_current_user: lambda: _user(role="member"),
        require_settings_admin: lambda: _user(),
        get_token_usage_report_service: lambda: service,
        get_token_quota_reset_service: lambda: reset,
    }


def _capabilities_service() -> MagicMock:
    service = MagicMock()
    service.for_user = AsyncMock(
        return_value=Capabilities(
            rag="enabled",
            routing_provider="default",
            answer_provider="groq",
            memory=True,
            can_manage_settings=False,
            llm_user_overrides=True,
            conversation_purge_days=30,
        ),
    )
    return service


def _signed_in(**services: Any) -> Callable[[], dict[Callable[..., Any], Any]]:
    def build() -> dict[Callable[..., Any], Any]:
        overrides: dict[Callable[..., Any], Any] = {get_current_user: lambda: _user()}
        overrides.update(services)
        return overrides

    return build


def _conversations() -> dict[Callable[..., Any], Any]:
    service = _conversation_service()
    messages = _message_service()
    return _signed_in()() | {
        get_conversation_service: lambda: service,
        get_message_service: lambda: messages,
    }


def _conversations_with_an_unconfirmed_send() -> dict[Callable[..., Any], Any]:
    service = _conversation_service()
    service.archive.return_value = [
        UnconfirmedSend(APPROVAL_ID, "email_send", SendOutcomeEnum.UNKNOWN)
    ]
    return _signed_in()() | {get_conversation_service: lambda: service}


def _memory_routes() -> dict[Callable[..., Any], Any]:
    service = _memory_service()
    return _signed_in()() | {get_user_memory_service: lambda: service}


def _chat() -> dict[Callable[..., Any], Any]:
    service = _chat_service()
    return _signed_in()() | {
        get_chat_service: lambda: service,
        require_generate: lambda: None,
        enforce_usage_limits: lambda: None,
        bind_library_acl: lambda: None,
    }


def _auth() -> dict[Callable[..., Any], Any]:
    service = _auth_service()
    return _signed_in()() | {get_authentication_service: lambda: service}


def _users() -> dict[Callable[..., Any], Any]:
    service = _user_service()
    return _signed_in()() | {get_user_service: lambda: service}


def _approvals() -> dict[Callable[..., Any], Any]:
    lifecycle, resume = _approval_services()
    confirmations = MagicMock()
    confirmations.show = AsyncMock(
        return_value=QuestionDTO(
            outcome="needs_confirmation", title="Allow?", text="To: a\nSubject: b", expires_at=LATER
        )
    )
    confirmations.answer = AsyncMock(return_value=resume.retry.return_value)
    confirmations.settle = AsyncMock(return_value=None)
    return {
        get_current_user: lambda: _user(role="member"),
        require_generate: lambda: None,
        get_approval_lifecycle_service: lambda: lifecycle,
        get_hitl_resume_service: lambda: resume,
        get_send_confirmation_service: lambda: confirmations,
    }


def _approval_draft() -> dict[Callable[..., Any], Any]:
    draft = ApprovalDraftDTO(
        approval_id=APPROVAL_ID,
        tool_name="email_send",
        route=SendRouteDTO(server="sandbox-messaging", sandbox=True),
        fields={"to": "client@example.org", "subject": "Hello", "body": "One\nTwo"},
        invalid_fields=(),
        fingerprint="f" * 64,
    )
    service = MagicMock()
    service.for_user = AsyncMock(return_value=draft)
    return _approvals() | {get_approval_draft_service: lambda: service}


def _connections() -> dict[Callable[..., Any], Any]:
    connections = MagicMock()
    status = ConnectionStatusDTO(
        integration="gmail",
        available=True,
        connection=ConnectionDTO(
            id="c" * 32,
            active=True,
            address="me@example.org",
            account="hash",
            connected_at=FROZEN,
        ),
    )
    connections.status = AsyncMock(return_value=status)
    connections.all = AsyncMock(return_value=(status,))
    connections.start = AsyncMock(
        return_value=StartedSignInDTO(url="https://accounts.example/o", browser="b" * 43)
    )
    connections.finish = AsyncMock(return_value="connected")
    connections.disconnect = AsyncMock(return_value=True)
    return {
        require_sender: lambda: _user(role="member"),
        get_connections: lambda: connections,
    }


def _admin() -> dict[Callable[..., Any], Any]:
    service = _settings_service()
    return {
        require_settings_admin: lambda: _user(),
        get_system_settings_service: lambda: service,
    }


def _mcp_audit() -> dict[Callable[..., Any], Any]:
    call = {
        "call_id": "8" * 32,
        "received_at": FROZEN,
        "finished_at": LATER,
        "user_id": USER_ID,
        "role": "member",
        "agent": "legal",
        "server": "sandbox-messaging",
        "tool": "send_message",
        "outcome": "completed",
        "reason": "ok",
        "rule": "messaging-tools",
        "latency_ms": 120,
        "content": "kept",
    }
    # Received, and nothing more is known.
    unfinished = AuditedCall(
        call_id="9" * 32,
        received_at=FROZEN,
        user_id=USER_ID,
        outcome="unfinished",
        content="erased",
    )
    page = AuditedCallPage(items=[AuditedCall(**call), unfinished], total=22)
    service = MagicMock()
    service.list_calls = AsyncMock(return_value=page)
    service.search_calls = AsyncMock(return_value=page)
    service.open_call = AsyncMock(
        return_value=OpenedCall(
            **call,
            # Null arguments are left out, like every null in our answers.
            request={"tool": "send_message", "arguments": {"to": "a@example.com", "cc": None}},
            result={"result": {"content": [{"type": "text", "text": "sent"}]}},
            opened=[AuditOpening(user_id=USER_ID, at=LATER)],
        )
    )
    return {
        require_audit_reader: lambda: _user(),
        get_mcp_audit_service: lambda: service,
    }


def _send_switches() -> dict[Callable[..., Any], Any]:
    state = SendSwitchesDTO(
        blocked_by_setting=False,
        switches=[
            SendSwitchDTO(blocked=False, changed_at=FROZEN, changed_by=USER_ID),
            SendSwitchDTO(server="sandbox-messaging", blocked=False),
            SendSwitchDTO(
                server="sandbox-messaging",
                tool="send_message",
                blocked=True,
                changed_at=LATER,
                changed_by="command:ops",
            ),
        ],
        running=1,
    )
    service = MagicMock(state=AsyncMock(return_value=state), change=AsyncMock(return_value=state))
    return {
        require_sends_manager: lambda: _user(),
        get_send_switches_service: lambda: service,
    }


def _capabilities() -> dict[Callable[..., Any], Any]:
    service = _capabilities_service()
    return _signed_in()() | {get_capabilities_service: lambda: service}


def _health() -> dict[Callable[..., Any], Any]:
    return {
        get_request_context: lambda: RequestContext(
            request_id=REQUEST_ID,
            trace_id="0af7651916cd43dd8448eb211c80319c",
        ),
    }


def _jwks() -> dict[Callable[..., Any], Any]:
    return {
        get_gateway_jwks: lambda: {
            "keys": [
                {
                    "kty": "EC",
                    "crv": "P-256",
                    "x": "golden-x",
                    "y": "golden-y",
                    "kid": "golden-kid",
                    "use": "sig",
                    "alg": "ES256",
                }
            ]
        },
    }


CHAT_FORM = {"data": {"conversation_id": CONV_ID, "message": "What does Article 21 protect?"}}

CASES: list[Case] = [
    Case("health", "GET", "/api/v1/health", "/api/v1/health", _health),
    Case(
        "jwks",
        "GET",
        "/api/v1/.well-known/jwks.json",
        "/api/v1/.well-known/jwks.json",
        _jwks,
    ),
    Case(
        "auth_login",
        "POST",
        "/api/v1/auth/login",
        "/api/v1/auth/login",
        _auth,
        {"data": {"username": "golden@example.com", "password": "pw"}},
    ),
    Case(
        "auth_logout",
        "POST",
        "/api/v1/auth/logout",
        "/api/v1/auth/logout",
        _auth,
        {"json": {"refresh_token": "refresh.jwt.golden"}},
    ),
    Case(
        "auth_access_token",
        "POST",
        "/api/v1/auth/access-token",
        "/api/v1/auth/access-token",
        _auth,
        {"json": {"refresh_token": "refresh.jwt.golden"}},
    ),
    Case(
        "users_register",
        "POST",
        "/api/v1/users",
        "/api/v1/users",
        _users,
        {
            "json": {
                "email": "golden@example.com",
                "password": "Str0ng-Passw0rd!",
                "confirm_password": "Str0ng-Passw0rd!",
            },
        },
    ),
    Case("users_get", "GET", f"/api/v1/users/{USER_ID}", "/api/v1/users/{user_id}", _users),
    Case(
        "users_update",
        "PATCH",
        f"/api/v1/users/{USER_ID}",
        "/api/v1/users/{user_id}",
        _users,
        {"json": {"first_name": "Changed", "gender": "other"}},
    ),
    Case(
        "conversations_create",
        "POST",
        "/api/v1/conversations",
        "/api/v1/conversations",
        _conversations,
        {"json": {"title": "Article 21 question"}},
    ),
    Case(
        "conversations_list",
        "GET",
        "/api/v1/conversations?offset=20&limit=20",
        "/api/v1/conversations",
        _conversations,
    ),
    Case(
        "conversations_get",
        "GET",
        f"/api/v1/conversations/{CONV_ID}",
        "/api/v1/conversations/{conversation_id}",
        _conversations,
    ),
    Case(
        "conversations_messages",
        "GET",
        f"/api/v1/conversations/{CONV_ID}/messages",
        "/api/v1/conversations/{conversation_id}/messages",
        _conversations,
    ),
    Case(
        "conversations_archive",
        "DELETE",
        f"/api/v1/conversations/{CONV_ID}",
        "/api/v1/conversations/{conversation_id}",
        _conversations,
    ),
    Case(
        "conversations_archive_unconfirmed_send",
        "DELETE",
        f"/api/v1/conversations/{CONV_ID}",
        "/api/v1/conversations/{conversation_id}",
        _conversations_with_an_unconfirmed_send,
    ),
    Case(
        "conversations_memory",
        "PUT",
        f"/api/v1/conversations/{CONV_ID}/memory",
        "/api/v1/conversations/{conversation_id}/memory",
        _conversations,
        {"json": {"memory_disabled": True}},
    ),
    Case("chat", "POST", "/api/v1/chat", "/api/v1/chat", _chat, CHAT_FORM),
    Case("chat_stream", "POST", "/api/v1/chat/stream", "/api/v1/chat/stream", _chat, CHAT_FORM),
    Case(
        "memory_settings_get",
        "GET",
        "/api/v1/memory/settings",
        "/api/v1/memory/settings",
        _memory_routes,
    ),
    Case(
        "memory_settings_put",
        "PUT",
        "/api/v1/memory/settings",
        "/api/v1/memory/settings",
        _memory_routes,
        {"json": {"enabled": False}},
    ),
    Case(
        "memory_items_list",
        "GET",
        "/api/v1/memory/items",
        "/api/v1/memory/items",
        _memory_routes,
    ),
    Case(
        "memory_items_create",
        "POST",
        "/api/v1/memory/items",
        "/api/v1/memory/items",
        _memory_routes,
        {"json": {"content": "prefers concise answers", "kind": "preference"}},
    ),
    Case(
        "memory_items_delete_all",
        "DELETE",
        "/api/v1/memory/items",
        "/api/v1/memory/items",
        _memory_routes,
    ),
    Case(
        "memory_items_get",
        "GET",
        f"/api/v1/memory/items/{MEMORY_ID}",
        "/api/v1/memory/items/{memory_id}",
        _memory_routes,
    ),
    Case(
        "memory_items_update",
        "PATCH",
        f"/api/v1/memory/items/{MEMORY_ID}",
        "/api/v1/memory/items/{memory_id}",
        _memory_routes,
        {"json": {"content": "prefers concise answers"}},
    ),
    Case(
        "memory_items_delete",
        "DELETE",
        f"/api/v1/memory/items/{MEMORY_ID}",
        "/api/v1/memory/items/{memory_id}",
        _memory_routes,
    ),
    Case(
        "approvals_draft",
        "GET",
        f"/api/v1/approvals/{APPROVAL_ID}/draft",
        "/api/v1/approvals/{approval_id}/draft",
        _approval_draft,
    ),
    Case(
        "approvals_decide",
        "POST",
        f"/api/v1/approvals/{APPROVAL_ID}",
        "/api/v1/approvals/{approval_id}",
        _approvals,
        {"json": {"decision": "approve", "draft_fingerprint": "f" * 64}},
    ),
    Case(
        "approvals_resume",
        "POST",
        f"/api/v1/approvals/{APPROVAL_ID}/resume",
        "/api/v1/approvals/{approval_id}/resume",
        _approvals,
    ),
    Case(
        "approvals_question",
        "GET",
        f"/api/v1/approvals/{APPROVAL_ID}/confirmation",
        "/api/v1/approvals/{approval_id}/confirmation",
        _approvals,
    ),
    Case(
        "approvals_answer",
        "POST",
        f"/api/v1/approvals/{APPROVAL_ID}/confirmation",
        "/api/v1/approvals/{approval_id}/confirmation",
        _approvals,
        {"json": {"allow": True}},
    ),
    Case(
        "approvals_renew",
        "POST",
        f"/api/v1/approvals/{APPROVAL_ID}/renew",
        "/api/v1/approvals/{approval_id}/renew",
        _approvals,
    ),
    Case("connections_list", "GET", "/api/v1/connections", "/api/v1/connections", _connections),
    Case(
        "connections_status",
        "GET",
        "/api/v1/connections/gmail",
        "/api/v1/connections/{integration}",
        _connections,
    ),
    Case(
        "connections_start",
        "POST",
        "/api/v1/connections/gmail/start",
        "/api/v1/connections/{integration}/start",
        _connections,
    ),
    Case(
        "connections_finish",
        "POST",
        "/api/v1/connections/gmail/finish",
        "/api/v1/connections/{integration}/finish",
        _connections,
        {"json": {"flow": "expired", "state": "s", "code": "c"}},
    ),
    Case(
        "connections_disconnect",
        "DELETE",
        "/api/v1/connections/gmail",
        "/api/v1/connections/{integration}",
        _connections,
    ),
    Case("capabilities", "GET", "/api/v1/capabilities", "/api/v1/capabilities", _capabilities),
    Case("admin_settings_list", "GET", "/api/v1/admin/settings", "/api/v1/admin/settings", _admin),
    Case(
        "admin_settings_test_llm",
        "POST",
        "/api/v1/admin/settings/test-local-llm",
        "/api/v1/admin/settings/test-local-llm",
        _admin,
        {"json": {"base_url": "http://ollama:11434", "model": "qwen3:8b"}},
    ),
    Case(
        "llm_providers",
        "GET",
        "/api/v1/settings/llm/providers",
        "/api/v1/settings/llm/providers",
        _llm_admin,
    ),
    Case(
        "llm_provider_sync",
        "POST",
        "/api/v1/settings/llm/providers/xai/sync",
        "/api/v1/settings/llm/providers/{provider}/sync",
        _llm_admin,
    ),
    Case(
        "llm_model_check",
        "POST",
        f"/api/v1/settings/llm/models/{GROK_FAST_ID}/check",
        "/api/v1/settings/llm/models/{model_id}/check",
        _llm_admin,
    ),
    Case(
        "llm_defaults_get",
        "GET",
        "/api/v1/settings/llm/defaults",
        "/api/v1/settings/llm/defaults",
        _llm_admin,
    ),
    Case(
        "llm_default_put",
        "PUT",
        "/api/v1/settings/llm/defaults/query",
        "/api/v1/settings/llm/defaults/{role}",
        _llm_admin,
        {"json": {"provider": "xai", "model": "latest"}},
    ),
    Case(
        "llm_key_encryption",
        "GET",
        "/api/v1/settings/llm/key-encryption",
        "/api/v1/settings/llm/key-encryption",
        _llm_admin,
    ),
    Case(
        "llm_key_put",
        "PUT",
        "/api/v1/settings/llm/keys/xai",
        "/api/v1/settings/llm/keys/{provider}",
        _llm_admin,
        {
            "json": {
                "kid": "0123456789abcdef",
                "epk_jwk": {"kty": "EC", "crv": "P-256", "x": "ZXBr", "y": "ZXBr"},
                "iv": "aXZpdml2aXZpdml2",
                "ciphertext": "Y2lwaGVydGV4dA",
            }
        },
    ),
    Case(
        "llm_key_delete",
        "DELETE",
        "/api/v1/settings/llm/keys/xai",
        "/api/v1/settings/llm/keys/{provider}",
        _llm_admin,
    ),
    Case(
        "llm_key_test",
        "POST",
        "/api/v1/settings/llm/keys/xai/test",
        "/api/v1/settings/llm/keys/{provider}/test",
        _llm_admin,
    ),
    Case("me_llm_get", "GET", "/api/v1/me/settings/llm", "/api/v1/me/settings/llm", _llm_me),
    Case(
        "me_llm_role_put",
        "PUT",
        "/api/v1/me/settings/llm/roles/query",
        "/api/v1/me/settings/llm/roles/{role}",
        _llm_me,
        {"json": {"model_id": LOCAL_MODEL_ID}},
    ),
    Case(
        "admin_settings_quota_get",
        "GET",
        "/api/v1/admin/settings/quota",
        "/api/v1/admin/settings/quota",
        _quota_admin,
    ),
    Case(
        "admin_settings_quota_put",
        "PUT",
        "/api/v1/admin/settings/quota",
        "/api/v1/admin/settings/quota",
        _quota_admin,
        {
            "json": {
                "limits": [
                    {"role": "member", "daily_tokens": 2_000_000, "weekly_tokens": 10_000_000},
                    {"role": "admin", "daily_tokens": None, "weekly_tokens": None},
                ],
                "limits_version": 2,
                "user_overrides": [
                    {"user_id": USER_ID, "quota_window": "daily", "limit": 5_000_000},
                    {"user_id": USER_ID, "quota_window": "weekly", "limit": None},
                ],
                "user_overrides_version": 2,
            },
        },
    ),
    Case("me_usage", "GET", "/api/v1/me/usage", "/api/v1/me/usage", _token_usage),
    Case(
        "admin_usage_users",
        "GET",
        "/api/v1/admin/usage/users?quota_window=weekly&date=2026-01-02&offset=20&limit=20",
        "/api/v1/admin/usage/users",
        _token_usage,
    ),
    Case(
        "admin_usage_reset",
        "POST",
        f"/api/v1/admin/usage/users/{USER_ID}/reset?quota_window=both",
        "/api/v1/admin/usage/users/{user_id}/reset",
        _token_usage,
    ),
    Case(
        "admin_usage_query",
        "GET",
        f"/api/v1/admin/usage/queries/{REQUEST_ID}",
        "/api/v1/admin/usage/queries/{request_id}",
        _token_usage,
    ),
    Case(
        "admin_mcp_calls_list",
        "GET",
        "/api/v1/admin/mcp-calls?outcome=completed&since=2026-01-01T00:00:00Z&limit=2",
        "/api/v1/admin/mcp-calls",
        _mcp_audit,
    ),
    Case(
        "admin_mcp_calls_search",
        "POST",
        "/api/v1/admin/mcp-calls/search",
        "/api/v1/admin/mcp-calls/search",
        _mcp_audit,
        {"json": {"recipient": "a@example.com", "reason": "Complaint 4711"}},
    ),
    Case(
        "admin_mcp_calls_open",
        "POST",
        f"/api/v1/admin/mcp-calls/{'8' * 32}/open",
        "/api/v1/admin/mcp-calls/{call_id}/open",
        _mcp_audit,
        {"json": {"reason": "Complaint 4711"}},
    ),
    Case(
        "admin_send_switches_get",
        "GET",
        "/api/v1/admin/send-switches",
        "/api/v1/admin/send-switches",
        _send_switches,
    ),
    Case(
        "admin_send_switches_change",
        "POST",
        "/api/v1/admin/send-switches",
        "/api/v1/admin/send-switches",
        _send_switches,
        {
            "json": {
                "server": "sandbox-messaging",
                "tool": "send_message",
                "blocked": True,
                "reason": "Incident 4711",
            }
        },
    ),
    Case(
        "admin_settings_get",
        "GET",
        "/api/v1/admin/settings/rag.enabled",
        "/api/v1/admin/settings/{key}",
        _admin,
    ),
    Case(
        "admin_settings_update",
        "PATCH",
        "/api/v1/admin/settings/rag.enabled",
        "/api/v1/admin/settings/{key}",
        _admin,
        {"json": {"value": False, "version": 3}},
    ),
    Case(
        "admin_settings_reset",
        "DELETE",
        "/api/v1/admin/settings/rag.enabled?version=4",
        "/api/v1/admin/settings/{key}",
        _admin,
    ),
]


# ----------------------------------------------------------------------
# harness
# ----------------------------------------------------------------------


class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz: Any = None) -> datetime:  # type: ignore[override]
        return FROZEN if tz is not None else FROZEN.replace(tzinfo=None)


@pytest.fixture(autouse=True)
def _frozen(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr("core.models.response.datetime", _FrozenDatetime)
    app_settings = get_settings().app
    monkeypatch.setattr(app_settings, "APP_NAME", "Juris AI")
    # Signed, and with the time in it.
    monkeypatch.setattr("api.v1.endpoints.connections.issue_flow", lambda **_: "signed-flow")
    monkeypatch.setattr(app_settings, "APP_VERSION", "0.0.0-golden")
    monkeypatch.setattr(app_settings, "ENVIRONMENT", "development")
    yield
    app.dependency_overrides.clear()


def _walk_routes(routes: Any, prefix: str = "") -> Iterator[tuple[str, APIRoute]]:
    """
    Every APIRoute with its full path. FastAPI >= 0.14x includes routers
    lazily (``_IncludedRouter``): its routes live on ``original_router``
    and its prefix on ``include_context``.
    """

    for route in routes:
        if isinstance(route, APIRoute):
            yield prefix + route.path, route
        elif hasattr(route, "original_router") and hasattr(route, "include_context"):
            yield from _walk_routes(
                route.original_router.routes,
                prefix + route.include_context.prefix,
            )


def _api_routes() -> dict[tuple[str, str], APIRoute]:
    return {
        (method, path): route
        for path, route in _walk_routes(app.routes)
        if path.startswith("/api/v1")
        for method in route.methods
    }


def test_every_api_route_has_a_golden_case() -> None:
    covered = {(case.method, case.route) for case in CASES}

    # One per route, and a second for the delete that has a body.
    assert len(CASES) == 64
    assert covered == set(_api_routes())


def _published_schema(case: Case, status: int, content_type: str) -> dict[str, Any] | None:
    spec = app.openapi()
    operation = spec["paths"][case.route][case.method.lower()]
    response = operation["responses"].get(str(status), {})
    media = response.get("content", {}).get(content_type.split(";")[0].strip())
    if media is None or not media.get("schema"):
        return None
    return {**media["schema"], "components": spec["components"]}


def _assert_matches_published_schema(case: Case, actual: dict[str, Any]) -> None:
    if actual["status"] == 204:
        assert actual["body"] == "", "a 204 must not carry a body"
        return

    content_type = actual["content_type"] or ""
    schema = _published_schema(case, actual["status"], content_type)
    assert (
        schema is not None
    ), f"{case.method} {case.route} publishes no schema for {actual['status']} {content_type}"
    validator = Draft202012Validator(schema)

    if content_type.startswith("text/event-stream"):
        events = [
            json.loads(line.removeprefix("data: "))
            for line in actual["body"].splitlines()
            if line.startswith("data: ")
        ]
        assert events
        for event in events:
            # The fixture's ``complete`` metadata is a hand-written dict that
            # predates the published schema; its bytes are pinned here, its
            # shape by test_stream_contract.py, which builds it the way
            # ChatService does.
            if event.get("is_final"):
                continue
            validator.validate(event)
        return

    validator.validate(json.loads(actual["body"]))


@pytest.mark.asyncio
@pytest.mark.parametrize("case", CASES, ids=[case.name for case in CASES])
async def test_response_bytes_match_the_golden(case: Case) -> None:
    app.dependency_overrides.update(case.overrides())

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://golden.test",
    ) as client:
        response = await client.request(case.method, case.path, **case.kwargs)

    actual = {
        "status": response.status_code,
        "content_type": response.headers.get("content-type"),
        "body": response.text,
    }

    golden_path = GOLDENS / f"{case.name}.json"
    if RECORD and not golden_path.exists():
        GOLDENS.mkdir(exist_ok=True)
        golden_path.write_text(json.dumps(actual, indent=2, ensure_ascii=False) + "\n")

    assert golden_path.exists(), f"missing golden {golden_path.name}"
    expected = json.loads(golden_path.read_text())
    assert actual == expected, INTENDED_CHANGES.get(case.name, "bytes changed")

    _assert_matches_published_schema(case, actual)
