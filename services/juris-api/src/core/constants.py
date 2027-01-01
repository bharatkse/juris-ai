"""
Application-wide constants.
Never put secrets here — those belong in config.py / .env.
"""

from __future__ import annotations

from http import HTTPStatus

# ------------------------------------------------------------------
# Error codes (API-level, stable contracts)
# ------------------------------------------------------------------
ERROR_INTERNAL_SERVER_ERROR = "INTERNAL_SERVER_ERROR"
ERROR_DOMAIN = "DOMAIN_ERROR"
ERROR_PERSISTENCE = "PERSISTENCE_ERROR"
ERROR_UNHANDLED = "UNHANDLED_EXCEPTION"
ERROR_BAD_REQUEST = "BAD_REQUEST"
ERROR_UNPROCESSABLE_ENTITY = "UNPROCESSABLE_ENTITY"
ERROR_UNAUTHORIZED = "UNAUTHORIZED"
ERROR_FORBIDDEN = "FORBIDDEN"
ERROR_VALIDATION = "VALIDATION_ERROR"
ERROR_NOT_FOUND = "RESOURCE_NOT_FOUND"
ERROR_CONFLICT = "RESOURCE_CONFLICT"
ERROR_METHOD_NOT_ALLOWED = "METHOD_NOT_ALLOWED"
ERROR_CONFIGURATION = "CONFIGURATION_ERROR"
ERROR_EXTERNAL_SERVICE = "EXTERNAL_SERVICE_ERROR"
ERROR_CACHE = "CACHE_ERROR"
ERROR_STORAGE = "STORAGE_ERROR"
ERROR_MESSAGE_QUEUE = "MESSAGE_QUEUE_ERROR"
ERROR_AI = "AI_ERROR"
ERROR_INFRASTRUCTURE = "INFRASTRUCTURE_ERROR"
# Stored as a cancelled turn's error_code (messages-design §4.1); never
# returned by the API as an error response.
ERROR_CLIENT_DISCONNECTED = "CLIENT_DISCONNECTED"

# Planning and AI-related errors
ERROR_PLANNING = "PLANNING_ERROR"
ERROR_PLAN_GENERATION = "PLAN_GENERATION_ERROR"
ERROR_PLAN_VALIDATION = "PLAN_VALIDATION_ERROR"
ERROR_PLANNING_TIMEOUT = "PLANNING_TIMEOUT"
ERROR_PLANNING_UNAVAILABLE = "PLANNING_UNAVAILABLE"
ERROR_PLANNING_LOCAL_MODEL_UNAVAILABLE = "PLANNING_LOCAL_MODEL_UNAVAILABLE"

# Execution and orchestration errors
ERROR_EXECUTION = "EXECUTION_ERROR"
ERROR_EXECUTION_TIMEOUT = "EXECUTION_TIMEOUT"
ERROR_STEP_EXECUTION = "STEP_EXECUTION_ERROR"
ERROR_COLLABORATION = "COLLABORATION_ERROR"

# Rate limiting / usage quota errors
ERROR_RATE_LIMIT_EXCEEDED = "RATE_LIMIT_EXCEEDED"
ERROR_USAGE_LIMIT_REACHED = "USAGE_LIMIT_REACHED"
ERROR_TOKEN_USAGE_QUERY_NOT_FOUND = "TOKEN_USAGE_QUERY_NOT_FOUND"
ERROR_REQUEST_TOKEN_QUOTA_EXCEEDED = "REQUEST_TOKEN_QUOTA_EXCEEDED"

# Registry and agent/tool errors
ERROR_REGISTRY = "REGISTRY_ERROR"

# RAG
ERROR_RAG_DISABLED = "RAG_DISABLED"
ERROR_RAG_UNAVAILABLE = "RAG_UNAVAILABLE"

# Runtime settings (system_settings)
ERROR_SETTINGS_KEY_NOT_FOUND = "SETTINGS_KEY_NOT_FOUND"
ERROR_SETTINGS_INVALID_VALUE = "SETTINGS_INVALID_VALUE"
ERROR_SETTINGS_VERSION_CONFLICT = "SETTINGS_VERSION_CONFLICT"
ERROR_SETTINGS_KEY_LOCKED = "SETTINGS_KEY_LOCKED"
ERROR_SETTINGS_RATE_LIMITED = "SETTINGS_RATE_LIMITED"
ERROR_LLM_USER_SETTINGS_DISABLED = "LLM_USER_SETTINGS_DISABLED"

# Provider API credentials (core/credentials.py)
ERROR_LLM_CREDENTIAL_MISSING = "LLM_CREDENTIAL_MISSING"
ERROR_LLM_CREDENTIAL_INVALID = "LLM_CREDENTIAL_INVALID"
ERROR_LLM_PROVIDER_INVALID = "LLM_PROVIDER_INVALID"
ERROR_LLM_KEY_ENTRY_DISABLED = "LLM_KEY_ENTRY_DISABLED"
ERROR_CREDENTIAL_TRANSPORT_KEY_INVALID = "CREDENTIAL_TRANSPORT_KEY_INVALID"

# A user's LLM models (core/llm_models.py)
ERROR_LLM_MODEL_NOT_FOUND = "LLM_MODEL_NOT_FOUND"
ERROR_LLM_MODEL_NOT_SELECTABLE = "LLM_MODEL_NOT_SELECTABLE"
ERROR_AGENT_REGISTRATION = "AGENT_REGISTRATION_ERROR"
ERROR_AGENT_NOT_FOUND = "AGENT_NOT_FOUND"
ERROR_TOOL_REGISTRATION = "TOOL_REGISTRATION_ERROR"
ERROR_TOOL_NOT_FOUND = "TOOL_NOT_FOUND"

# Agent-specific errors
ERROR_AGENT = "AGENT_ERROR"
ERROR_AGENT_EXECUTION = "AGENT_EXECUTION_ERROR"
ERROR_AGENT_CAPABILITY = "AGENT_CAPABILITY_ERROR"
ERROR_AGENT_COLLABORATION = "AGENT_COLLABORATION_ERROR"

# Tool-specific errors
ERROR_TOOL = "TOOL_ERROR"
ERROR_TOOL_EXECUTION = "TOOL_EXECUTION_ERROR"
ERROR_TOOL_VALIDATION = "TOOL_VALIDATION_ERROR"
ERROR_TOOL_CONFIGURATION = "TOOL_CONFIGURATION_ERROR"

# LLM-specific errors
ERROR_LLM = "LLM_ERROR"
ERROR_LLM_PROVIDER = "LLM_PROVIDER_ERROR"
ERROR_LLM_TIMEOUT = "LLM_TIMEOUT"
ERROR_LLM_RESPONSE = "LLM_RESPONSE_ERROR"
ERROR_LLM_STRUCTURED_OUTPUT = "LLM_STRUCTURED_OUTPUT_ERROR"

# Orchestration errors
ERROR_ORCHESTRATION = "ORCHESTRATION_ERROR"

# Aggregation errors
ERROR_AGGREGATION_FAILED = "AGGREGATION_FAILED"

# ------------------------------------------------------------------
# Common HTTP statuses (optional but explicit)
# ------------------------------------------------------------------

HTTP_400_BAD_REQUEST = HTTPStatus.BAD_REQUEST
HTTP_404_NOT_FOUND = HTTPStatus.NOT_FOUND
HTTP_500_INTERNAL_SERVER_ERROR = HTTPStatus.INTERNAL_SERVER_ERROR
HTTP_200_OK = HTTPStatus.OK
HTTP_201_CREATED = HTTPStatus.CREATED
HTTP_202_ACCEPTED = HTTPStatus.ACCEPTED
HTTP_204_NO_CONTENT = HTTPStatus.NO_CONTENT
HTTP_422_UNPROCESSABLE_ENTITY = HTTPStatus.UNPROCESSABLE_ENTITY
HTTP_409_CONFLICT = HTTPStatus.CONFLICT
HTTP_410_GONE = HTTPStatus.GONE
HTTP_503_SERVICE_UNAVAILABLE = HTTPStatus.SERVICE_UNAVAILABLE
HTTP_504_GATEWAY_TIMEOUT = HTTPStatus.GATEWAY_TIMEOUT
HTTP_401_UNAUTHORIZED = HTTPStatus.UNAUTHORIZED
HTTP_403_FORBIDDEN = HTTPStatus.FORBIDDEN
HTTP_413_CONTENT_TOO_LARGE = HTTPStatus.REQUEST_ENTITY_TOO_LARGE
HTTP_429_TOO_MANY_REQUESTS = HTTPStatus.TOO_MANY_REQUESTS

# ------------------------------------------------------------------
# Chat attachments
# ------------------------------------------------------------------
# The content types ParserTool (agentic/tools/library/parser.py) can
# read. Uploads of any other type are refused (api/helpers/files.py).
PDF_CONTENT_TYPE = "application/pdf"
DOCX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
TEXT_CONTENT_TYPE = "text/plain"
MARKDOWN_CONTENT_TYPE = "text/markdown"

SUPPORTED_UPLOAD_CONTENT_TYPES: frozenset[str] = frozenset(
    {PDF_CONTENT_TYPE, DOCX_CONTENT_TYPE, TEXT_CONTENT_TYPE, MARKDOWN_CONTENT_TYPE},
)

# ------------------------------------------------------------------
# API
# ------------------------------------------------------------------
API_V1_PREFIX = "/api/v1"


# ------------------------------------------------------------------
# Pagination defaults
# ------------------------------------------------------------------
DEFAULT_PAGE_SIZE: int = 10
MAX_PAGE_SIZE: int = 100
MIN_PAGE_SIZE: int = 1
DEFAULT_PAGE = 1

# ------------------------------------------------------------------
# Application defaults
# ------------------------------------------------------------------
DEFAULT_APP_NAME = "Legal AI Assistant"

# ── API ───────────────────────────────────────────────────────────────────────
API_VERSION: str = "v1"
API_TITLE: str = "Juris AI"
HEALTH_ENDPOINT: str = "/health"

# ── Logging ───────────────────────────────────────────────────────────────────
LOG_REQUEST_BODY_MAX_CHARS: int = 500
LOG_RESPONSE_BODY_MAX_CHARS: int = 500

# ── Cache key prefixes ────────────────────────────────────────────────────────
CACHE_PREFIX_SEARCH: str = "search:"
CACHE_PREFIX_GENERATE: str = "generate:"
CACHE_PREFIX_EMBEDDING: str = "embedding:"
CACHE_PREFIX_DOCUMENT: str = "document:"

DEFAULT_CONVERSATION_TITLE: str = "New Conversation"

# ── User memory ───────────────────────────────────────────────────────────────
# Sliding retention window: a memory expires this many days after it was
# last used (see UserMemoryRepository -- expired rows are treated as
# inactive at query time). PLACEHOLDER, not a legal determination.
#
# TODO(legal): replace with the confirmed retention period for this
# product's jurisdiction and matter types before this ships to real
# users. This is the only place the window is defined -- everything
# else derives expires_at from it.
USER_MEMORY_RETENTION_DAYS: int = 120

# One atomic fact, not a paragraph. Mirrored as the user_memories.content
# column width in migration a4c1e7d92b35 -- widening it needs a new migration.
USER_MEMORY_MAX_CONTENT_CHARS: int = 300

# Hard ceiling on stored memories per user. Extraction is best-effort and
# there is no consolidation job yet (Phase 2), so this bounds growth.
USER_MEMORY_MAX_PER_USER: int = 200

# Read-path selection (see UserMemoryService.retrieve_for_prompt).
USER_MEMORY_RETRIEVAL_TOP_K: int = 5
USER_MEMORY_MAX_PROFILE_ITEMS: int = 3

# Cosine-similarity floor for a non-profile memory to be injected.
# UNCALIBRATED placeholder: BGE-style embeddings score even unrelated short
# texts well above zero, so this must be tuned against real memories before
# it can be trusted. Profile-kind items bypass it by design.
USER_MEMORY_MIN_SIMILARITY: float = 0.5

# Recency tie-breaker added to similarity: a memory used today gets the
# full bonus, decaying linearly to zero over the window. Deliberately small
# so it reorders near-ties without letting a stale-but-recent fact outrank
# a genuinely relevant one.
USER_MEMORY_RECENCY_BONUS_MAX: float = 0.05
USER_MEMORY_RECENCY_WINDOW_DAYS: int = 30

# Token cap for the whole <user_memory> block, enforced at retrieval time
# because fit_to_budget never truncates the system side of a prompt.
USER_MEMORY_MAX_PROMPT_TOKENS: int = 400

# Write path (see UserMemoryExtractor). Extraction runs once at least
# this many new USER messages have accumulated since the conversation's
# extraction watermark.
USER_MEMORY_EXTRACTION_TURN_INTERVAL: int = 6

# Bounds on a single extraction call: how many pending USER messages are
# considered (oldest first, the rest wait for the next pass), how much of
# each is sent (a pasted document must not become the prompt), and how
# many existing memories are shown to the model for dedupe/supersede.
USER_MEMORY_EXTRACTION_MAX_MESSAGES: int = 30
USER_MEMORY_EXTRACTION_MESSAGE_MAX_CHARS: int = 2000
USER_MEMORY_EXTRACTION_CONTEXT_K: int = 8
USER_MEMORY_EXTRACTION_MAX_OUTPUT_TOKENS: int = 700
USER_MEMORY_EXTRACTION_MAX_OPERATIONS: int = 8

# Operations the model reports below this confidence are dropped.
# UNCALIBRATED placeholder, like USER_MEMORY_MIN_SIMILARITY: model-stated
# confidence is not a measured probability.
USER_MEMORY_MIN_EXTRACTION_CONFIDENCE: float = 0.6

# Test DB Configuration. Default only: pytest sets TEST_DATABASE_URL to a
# per-run database in a temp directory (services/juris-api/conftest.py).
TEST_DB_URL = "sqlite+aiosqlite:///./pytests.db"


# Default Auth Configuration
DEFAULT_JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
# Refresh-token lifetime in seconds (REFRESH_TOKEN_TTL overrides it). Each
# rotation issues a successor with a fresh lifetime.
DEFAULT_REFRESH_TOKEN_TTL_SECONDS: int = 7 * 24 * 60 * 60
# A rotated refresh token presented again within this many seconds of its
# rotation re-issues the same successor pair (parallel requests from one
# browser); later, it counts as reuse and revokes the token's family.
REFRESH_TOKEN_REUSE_GRACE_SECONDS: int = 10

# Keys of agent_actions.result for an approved call. "tool_result" is present
# once the call was made (or refused), so it is never made again.
# "send_outcome" is a SendOutcomeEnum value; rows written before it existed
# don't have it (application/services/approval_state.py).
TOOL_RESULT_KEY: str = "tool_result"
SEND_OUTCOME_KEY: str = "send_outcome"
# With "not_sent": a NotSentReasonEnum value, and when a retry can work (ISO).
NOT_SENT_REASON_KEY: str = "not_sent_reason"
RETRY_AT_KEY: str = "retry_at"
# True once a message told the user what became of the send, so that a retry doesn't
# say it again. Also in that message's metadata, next to RESUMED_ACTION_KEY.
SEND_REPORTED_KEY: str = "send_reported"
# Metadata of a message that follows an approval: the id of its action.
RESUMED_ACTION_KEY: str = "resumed_agent_action_id"

# RBAC role given to every user unless changed in the database (the
# users.role column default). What a role grants is data, in the roles
# table, not code.
DEFAULT_USER_ROLE: str = "member"
ADMIN_USER_ROLE: str = "admin"
READER_USER_ROLE: str = "reader"


API_DESCRIPTION = """
## Juris-AI

Juris-AI is an AI-powered legal assistant API supporting:

- User authentication and authorization
- Conversation management
- AI-powered chat
- Document management
- Agent orchestration
- Human-in-the-loop approval workflows
- Agent action authorization and execution
- Long-term user memory (opt-in, cross-conversation preference/profile facts)

### Authentication

Protected endpoints use JWT Bearer authentication.

Authenticate using:

`POST /api/v1/auth/login`

Then click **Authorize** in Swagger UI and provide the issued
Bearer token.

### API Version

Current API version: `v1`
"""
