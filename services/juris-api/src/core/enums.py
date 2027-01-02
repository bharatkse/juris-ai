"""
All enumerations used across the application.

Str-based enums provide JSON-friendly serialization while keeping
application state explicit and type-safe.
"""

from enum import StrEnum


class JWTAlgorithmEnum(StrEnum):
    """
    Supported JWT signing algorithms.
    """

    HS256 = "HS256"
    HS384 = "HS384"
    HS512 = "HS512"

    RS256 = "RS256"
    RS384 = "RS384"
    RS512 = "RS512"


class EnvironmentEnum(StrEnum):
    DEVELOPMENT = "development"
    STAGING = "staging"
    PRODUCTION = "production"
    TESTING = "testing"


class CacheBackendEnum(StrEnum):
    MEMORY = "memory"
    REDIS = "redis"


class GenderEnum(StrEnum):
    MALE = "male"
    FEMALE = "female"
    OTHER = "other"


class MessageRoleEnum(StrEnum):
    """
    Supported chat message roles.
    """

    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"
    TOOL = "tool"
    TEST = "test"


class AnswerCompletenessEnum(StrEnum):
    """
    What clients say about an answer that may not be whole
    (``completeness`` in the response metadata; absent for any other answer).
    """

    # It stopped before it was finished, twice. Saved with the message status
    # of the same name.
    INCOMPLETE = "incomplete"
    # It lists fewer items than its source, twice. The check can be wrong, so
    # the message status stays ``complete``.
    LIST_MAY_BE_SHORT = "list_may_be_short"


class MessageStatusEnum(StrEnum):
    """
    Lifecycle of a stored message (messages-design §4.1).

    USER messages are always COMPLETE. An ASSISTANT message is STREAMING
    from turn start until it is finalized: the turn is in progress (the
    answer is built whole before it is sent, so there is no partial
    content). INCOMPLETE: a finalized answer whose text stopped before it was
    finished; it is an answer everywhere else (history, summaries). Stored
    as the value, in a plain varchar column.
    """

    STREAMING = "streaming"
    COMPLETE = "complete"
    INCOMPLETE = "incomplete"
    FAILED = "failed"
    CANCELLED = "cancelled"


class AnswerBasisEnum(StrEnum):
    """
    What an accepted assistant answer rests on (``answer_basis`` in its
    metadata). The answer text carries no label for it; clients show one.

    LIBRARY: judged against passages retrieved from the indexed library.
    GENERAL_KNOWLEDGE: the library had nothing on the question (or
    document search is off), so the answer comes from general knowledge
    and cites nothing. TOOL_EVIDENCE: built from tool or upload results
    with document search off, accepted without evidence scoring.
    """

    LIBRARY = "library"
    GENERAL_KNOWLEDGE = "general_knowledge"
    TOOL_EVIDENCE = "tool_evidence"


class SortOrderEnum(StrEnum):
    ASC = "asc"
    DESC = "desc"


class AgentTypeEnum(StrEnum):
    """
    Supported agent types.
    """

    LEGAL = "legal"
    CONTRACT = "contract"


class LibraryStatusEnum(StrEnum):
    """
    Upload file processing status.
    """

    UPLOADED = "uploaded"
    READY = "ready"
    FAILED = "failed"


class KnowledgeStatusEnum(StrEnum):
    """
    Knowledge source processing status.
    """

    UPLOADED = "uploaded"
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"
    DELETED = "deleted"


class LibrarySourceEnum(StrEnum):
    FILE = "file"
    WEBSITE = "website"
    TEXT = "text"
    CLOUD_STORAGE = "cloud_storage"


class KnowledgeSourceEnum(StrEnum):
    FILE = "file"
    WEBSITE = "website"
    TEXT = "text"
    CLOUD_STORAGE = "cloud_storage"


class StorageTypeEnum(StrEnum):
    """
    Supported storage providers.
    """

    LOCAL = "local"
    S3 = "s3"
    AZURE_BLOB = "azure_blob"
    GCS = "gcs"
    MINIO = "minio"


class IntentEnum(StrEnum):
    """
    Supported planning intents.
    """

    GENERAL = "general"
    LEGAL_RESEARCH = "legal_research"
    CONTRACT_REVIEW = "contract_review"
    CONTRACT_ANALYSIS = "contract_analysis"
    CLAUSE_EXTRACTION = "clause_extraction"
    RISK_ANALYSIS = "risk_analysis"
    # Draft or prepare a new document (agreement, deed, notice, NDA,
    # affidavit, petition). Carried to the agent in each step's metadata
    # ("intent"): the general-knowledge gate reads a draft's numbered
    # clauses as its own structure, not as citations (JA-125).
    DRAFTING = "drafting"


class ExecutionModeEnum(StrEnum):
    """
    Supported execution modes.

    The execution mode is part of the planning contract.
    Runtime topology is derived from plan dependencies and
    executed by LangGraph.
    """

    SEQUENTIAL = "sequential"
    PARALLEL = "parallel"
    HYBRID = "hybrid"


class ExecutionStatusEnum(StrEnum):
    """
    Runtime execution status.
    """

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    SKIPPED = "skipped"
    WAITING_FOR_APPROVAL = "waiting_for_approval"


class RetrievalSourceEnum(StrEnum):
    """
    Sources of retrieved content.
    """

    WEB = "web"
    DOCUMENT = "document"
    VECTOR = "vector"
    DATABASE = "database"
    MEMORY = "memory"


class AttachmentTypeEnum(StrEnum):
    """
    Supported attachment types.
    """

    PDF = "pdf"
    DOCX = "docx"
    IMAGE = "image"
    TEXT = "text"
    OTHER = "other"


class RequestSourceEnum(StrEnum):
    """
    Sources of orchestration requests.
    """

    CHAT = "chat"
    API = "api"
    TOOL = "tool"


# ============================================================================
# Authorization
# ============================================================================


class AuthorizationDecisionEnum(StrEnum):
    """
    Result of an authorization evaluation.

    This represents whether an actor is permitted to perform
    a requested operation.
    """

    ALLOW = "allow"
    DENY = "deny"


class ApprovalPolicyDecisionEnum(StrEnum):
    """
    Result of evaluating whether an authorized action requires
    human approval.

    This is a policy decision, not the lifecycle state of an
    approval request.
    """

    ALLOW = "allow"
    REQUIRE_APPROVAL = "require_approval"


# ============================================================================
# Agent Actions
# ============================================================================


class ActionTypeEnum(StrEnum):
    """
    Categories of executable actions.

    AGENT_CALL represents agent-to-agent execution and allows
    the same action authorization path to be used for both
    tool actions and agent interactions.
    """

    GENERAL = "general"
    READ = "read"
    ANALYZE = "analyze"
    GENERATE = "generate"
    UPDATE = "update"
    DELETE = "delete"
    SEND = "send"
    # A user permission, not an agent action: change runtime settings
    # (system_settings, the admin settings API). Granted by the admin role.
    MANAGE_SETTINGS = "manage_settings"
    # Another one: read the MCP gateway's audit of tool calls.
    READ_AUDIT = "read_audit"
    # And another: switch sends through the gateway off and on.
    MANAGE_SENDS = "manage_sends"
    SUBMIT = "submit"
    EXTERNAL = "external"
    AGENT_CALL = "agent_call"
    TOOL_CALL = "tool"


class AgentActionStatusEnum(StrEnum):
    """
    Lifecycle state of a persisted executable agent action.
    """

    DRAFT = "draft"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXECUTING = "executing"
    COMPLETED = "completed"
    FAILED = "failed"
    EXPIRED = "expired"


# ============================================================================
# Human Approval
# ============================================================================


class ApprovalStatusEnum(StrEnum):
    """
    Lifecycle state of a persisted human approval request.

    An Approval record exists only when human approval is required.
    """

    WAITING = "waiting"
    APPROVED = "approved"
    REJECTED = "rejected"
    EDITED = "edited"
    EXPIRED = "expired"
    # Its conversation was deleted before anything was sent. Final.
    CANCELLED = "cancelled"


class ApprovalDecisionEnum(StrEnum):
    """
    Decision submitted by a human for an approval request.

    This is intentionally separate from ApprovalStatusEnum:
    a decision is an input, while status is persisted state.
    """

    APPROVE = "approve"
    REJECT = "reject"
    EDIT = "edit"


class HitlResumeStatusEnum(StrEnum):
    """
    Outcome of resuming a paused execution after an approval decision.

    Reported alongside the decision, which is committed before resume
    runs and stands whatever this outcome is.
    """

    COMPLETED = "completed"
    FAILED = "failed"
    NOT_RESUMED = "not_resumed"
    # Another request is already resuming this approval's action.
    IN_PROGRESS = "in_progress"


class SendOutcomeEnum(StrEnum):
    """
    What happened to the message a user approved, apart from whether the
    conversation went on afterwards (HitlResumeStatusEnum).
    """

    # Claimed by a request that may still be sending it.
    SENDING = "sending"
    SENT = "sent"
    # Proven not to have started, so the same approval can still send it.
    NOT_SENT = "not_sent"
    # Definitely not carried out, and it won't be.
    REFUSED = "refused"
    # Google asked the user to confirm it and waits. Nothing was sent.
    NEEDS_CONFIRMATION = "needs_confirmation"
    # It may have been sent. Never sent again; the user has to check.
    UNKNOWN = "unknown"


class NotSentReasonEnum(StrEnum):
    """Why an approved message was held back. Absent when it simply failed to go out."""

    # The send limits (config/send_limits.py).
    USER_HOUR_LIMIT = "user_hour_limit"
    USER_DAY_LIMIT = "user_day_limit"
    GLOBAL_DAY_LIMIT = "global_day_limit"
    # The sends could not be counted, so none is allowed.
    SEND_COUNT_UNAVAILABLE = "send_count_unavailable"
    # The MCP gateway (mcp_gateway/errors.py): the call had no approval, or one
    # for something else; its token was not accepted, mostly because it
    # expired; or the gateway could not check whether the approval was used.
    APPROVAL_MISSING = "approval_missing"
    APPROVAL_MISMATCH = "approval_mismatch"
    APPROVAL_TOKEN_REFUSED = "approval_token_refused"
    APPROVAL_UNAVAILABLE = "approval_unavailable"
    # Sends are switched off in the gateway: all, this server's or this tool's.
    SENDS_BLOCKED = "sends_blocked"
    # The server has no route through the MCP gateway; there is no other way.
    DIRECT_SEND_REFUSED = "direct_send_refused"
    # The user's Gmail connection: ended, another one than they approved with, or
    # Google could not be asked about it.
    CONNECTION_ENDED = "connection_ended"
    CONNECTION_CHANGED = "connection_changed"
    CONNECTION_UNAVAILABLE = "connection_unavailable"
    # Who may be written to (RECIPIENT_ALLOWLIST of the gateway). The user's own
    # address is not among them: Gmail sends that without asking.
    RECIPIENT_NOT_ALLOWED = "recipient_not_allowed"
    RECIPIENT_IS_SENDER = "recipient_is_sender"
    MESSAGE_INVALID = "message_invalid"
    # Everyone's requests to Google in 24 hours.
    PROVIDER_DAY_LIMIT = "provider_day_limit"
    # Google's question: about something else than the message, asked again after
    # the user allowed it, or never answered.
    CONFIRMATION_MISMATCH = "confirmation_mismatch"
    CONFIRMATION_REPEATED = "confirmation_repeated"
    CONFIRMATION_EXPIRED = "confirmation_expired"
    # Google itself, or the user's Google administrator, doesn't allow it.
    PROVIDER_BLOCKED = "provider_blocked"
    ADMIN_BLOCKED = "admin_blocked"
    # With the outcome "refused": the user answered Google's question with no.
    USER_DECLINED = "user_declined"


# Only a new approval helps: the old one names another connection.
NEEDS_NEW_APPROVAL = frozenset(
    {NotSentReasonEnum.CONNECTION_ENDED, NotSentReasonEnum.CONNECTION_CHANGED}
)


# ============================================================================
# Actors
# ============================================================================


class ActorTypeEnum(StrEnum):
    """
    Actor responsible for initiating an executable action.
    """

    USER = "user"
    AGENT = "agent"


# ============================================================================
# Compliance Log
# ============================================================================


class ComplianceEventTypeEnum(StrEnum):
    """
    Kind of fact recorded in the compliance_log table -- one row per
    discrete auditable event in a request's lifecycle, not a status.

    See application/services/compliance_log.py for the no-raw-content
    rule each event type's payload must follow (never verbatim
    message/response text, retrieved chunk text, or matched PII
    substrings -- identifiers, hashes, and counts only).
    """

    REQUEST_RECEIVED = "request_received"
    RETRIEVAL_PERFORMED = "retrieval_performed"
    PLAN_CREATED = "plan_created"
    TOOL_CALL_EXECUTED = "tool_call_executed"
    AGENT_DECISION = "agent_decision"
    GUARDRAIL_FIRED = "guardrail_fired"
    HITL_APPROVAL_DECISION = "hitl_approval_decision"
    RESPONSE_RETURNED = "response_returned"
    # A change to, or use of, a user's long-term memory. The specific
    # operation is in the payload (see UserMemoryOperationEnum). One
    # event type rather than one per operation: a native Postgres enum
    # value can never be removed, so this stays minimal.
    MEMORY_OPERATION = "memory_operation"


# ============================================================================
# Conversation purge
# ============================================================================


class RetentionRecordKindEnum(StrEnum):
    """What a row of retention_records says was done."""

    CONVERSATION_PURGED = "conversation_purged"
    COMPLIANCE_HASHES_CONVERTED = "compliance_hashes_converted"


class PurgeBlockerEnum(StrEnum):
    """What a deleted conversation still waits for before it is purged."""

    # Saved by LangGraph; the agent state cleanup deletes it.
    AGENT_STATE = "agent_state"
    # The state is gone, but the cleanup hasn't looked a second time.
    RUN_RECORD = "run_record"
    SENDING = "sending"
    # Nothing deletes the files themselves yet.
    STORED_FILES = "stored_files"


# ============================================================================
# User memory
# ============================================================================


class UserMemoryKindEnum(StrEnum):
    """
    Category of a durable, user-stated fact.

    Phase 1 stores only facts that describe the user's own working
    preferences/profile. Nothing here identifies a client or a matter.
    """

    PREFERENCE = "preference"
    PROFILE = "profile"
    FACT = "fact"


class UserMemoryStatusEnum(StrEnum):
    """
    Lifecycle state of a user memory.

    Only ACTIVE rows are ever injected into a prompt. PENDING is
    reserved for facts awaiting the user's confirmation; SUPERSEDED
    marks a fact replaced by a newer one.
    """

    ACTIVE = "active"
    SUPERSEDED = "superseded"
    PENDING = "pending"


class UserMemoryScopeEnum(StrEnum):
    """
    What a memory is scoped to.

    Only USER exists today, and user_memories carries a CHECK
    constraint that rejects anything else. A "matter" scope requires a
    matters model with hard isolation between matters and is deliberately
    absent: widening this needs a migration, not just a new member here.
    """

    USER = "user"


class UserMemoryOperationEnum(StrEnum):
    """
    What happened to a user's long-term memory, as recorded in the
    compliance log's MEMORY_OPERATION payload.

    The compliance log is insert-only and retained indefinitely by
    default, so it can never honour an erasure request. These events
    therefore carry identifiers, counts and a content hash only -- never
    memory text.
    """

    STORED = "stored"
    UPDATED = "updated"
    SUPERSEDED = "superseded"
    DELETED = "deleted"
    DELETED_ALL = "deleted_all"
    PURGED_EXPIRED = "purged_expired"
    CONSENT_GRANTED = "consent_granted"
    CONSENT_WITHDRAWN = "consent_withdrawn"
    INJECTED = "injected"
