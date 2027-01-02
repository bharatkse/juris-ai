/**
 * API types for the web client.
 *
 * Wire shapes are aliases of the generated OpenAPI schemas
 * (`openapi.d.ts`, from `make openapi-dump` + `make web-api-types`), so a
 * backend change that breaks the client fails `typecheck`. Null fields are
 * omitted on the wire, which the schemas reflect as optional properties.
 * Deprecated wire aliases (`parent_event_id`, `user_event`/`assistant_event`)
 * are left out on purpose; the stream's `*_event_id` stay, marked
 * @deprecated (see ChatStreamCompleteMetadata).
 *
 * The types marked "client-side" have no backend schema: BFF results,
 * caches, and the free-form `metadata` a message stores.
 */
import type { components } from "@/types/openapi";

type Schemas = components["schemas"];

// --- Users and auth -------------------------------------------------------

export type User = Schemas["UserResponse"];

/** Client-side: what the BFF's /api/auth/me returns. */
export interface AuthResult {
  authenticated: boolean;
  user?: User;
}

/** The profile form always sends every field (null clears one). */
export type UpdateProfileInput = Required<Schemas["UpdateUserProfileRequest"]>;

// --- Lists -----------------------------------------------------------------

export type Pagination = Schemas["PaginationModel"];

/** The shape of every list response (`ConversationListResponse`, ...). */
export interface Paginated<T> {
  items: T[];
  pagination: Pagination;
}

// --- Conversations and messages -------------------------------------------

export type Conversation = Schemas["ConversationResponse"];
export type ConversationDeleted = Schemas["ConversationDeletedResponse"];

export type ConversationRole = Schemas["MessageRoleEnum"];

/**
 * `complete` for user messages and finished answers; an answer is
 * `streaming` while its turn runs, `failed`/`cancelled` (empty content,
 * with `error_code`) when the turn did not finish.
 */
export type MessageStatus = Schemas["MessageStatusEnum"];

export type Citation = Schemas["Citation"];
export type Source = Schemas["Source"];
export type Usage = Schemas["ResponseTokenUsage"];
export type ResponseMetadata = Schemas["ResponseMetadata"];
export type AIResponse = Schemas["AIResponse"];

/** A message as the API sends it. */
export type MessageResponse = Omit<Schemas["MessageResponse"], "parent_event_id">;

/**
 * Client-side: a message's `metadata` is a free-form record on the API.
 * An assistant message stores its ResponseMetadata plus `approval` (and
 * `guardrail`); a user message its `attachments`. `normalizeMessage` folds
 * the message's `citations`/`sources` in, and a finished stream its `usage`.
 */
export type MessageMetadata = Partial<ResponseMetadata> & {
  approval?: ApprovalMetadata | null;
  citations?: Citation[];
  sources?: Source[];
  usage?: Usage;
  attachments?: Array<{ name: string; size?: number; type?: string }>;
  [key: string]: unknown;
};

/** Client-side: a MessageResponse after `normalizeMessage`. */
export type Message = Omit<
  MessageResponse,
  "parent_message_id" | "error_code" | "metadata" | "citations" | "sources"
> & {
  parent_message_id: string | null;
  error_code?: string | null;
  metadata: MessageMetadata;
};

// --- Approvals -------------------------------------------------------------

export type ApprovalStatus = Schemas["ApprovalStatusEnum"];
export type ApprovalDecision = Schemas["ApprovalDecisionEnum"];
export type NotSentReason = Schemas["NotSentReasonEnum"];

/** POST /approvals/{id} and /approvals/{id}/resume. */
export type ApprovalDecisionResponse = Schemas["ApprovalResponse"];

/** GET /approvals/{id}/draft: the message, as it will be sent. */
export type ApprovalDraft = Schemas["ApprovalDraftResponse"];

/** GET /approvals/{id}/confirmation: Google's question about an approved email. */
export type ApprovalQuestion = Schemas["ApprovalQuestionResponse"];

// --- Connections -------------------------------------------------------------

export type IntegrationStatus = Schemas["IntegrationResponse"];
export type Integrations = Schemas["IntegrationsResponse"];
export type Disconnected = Schemas["DisconnectedResponse"];
export type ConnectionSignInResult =
  Schemas["ConnectionSignInResultResponse"]["result"];

/**
 * Client-side: what the web knows about one approval, merged from the
 * message metadata / `complete` event (`ChatStreamApproval`) and later
 * decisions. The message itself is loaded separately (`ApprovalDraft`).
 */
export type ApprovalMetadata = Schemas["ChatStreamApproval"] &
  Partial<
    Pick<
      ApprovalDecisionResponse,
      | "agent_action_id"
      | "requested_by"
      | "created_at"
      | "resume_status"
      | "send_outcome"
      | "can_retry"
      | "not_sent_reason"
      | "retry_at"
      | "can_renew"
      | "from_own_account"
    >
  >;

// --- Chat ------------------------------------------------------------------

/** POST /chat as the API sends it (deprecated fields included). */
export type ChatResponseBody = Schemas["ChatResponse"];

/**
 * Client-side: POST /chat after `sendChat`, its messages normalized and the
 * deprecated `user_event`/`assistant_event` dropped.
 */
export type ChatResponse = Pick<
  ChatResponseBody,
  "conversation_id" | "response" | "usage_warning"
> & {
  user_message: Message;
  assistant_message: Message;
};

export type ChatStreamLifecycleMetadata = Schemas["ChatStreamMessageMetadata"];
export type ChatStreamMessage = Schemas["ChatStreamMessageEvent"];

export type ChatStreamCorrection = Schemas["ChatStreamCorrectionEvent"];
export type ChatStreamCorrectionReason = Schemas["ChatStreamCorrectionMetadata"]["reason"];

// The stream's metadata schemas allow extra keys (an index signature), and
// Omit<> over one collapses the known keys, so these are plain aliases: the
// deprecated `*_event_id` stay visible here, marked @deprecated.
export type ChatStreamCompleteMetadata = Schemas["ChatStreamCompleteMetadata"];
export type ChatStreamComplete = Schemas["ChatStreamCompleteEvent"];

/** Client-side: answer details cached per assistant message id. */
export interface AssistantAnswerDetails {
  citations: Citation[];
  sources: Source[];
  usage?: Usage;
}

export type ConversationAnswerCache = Record<string, AssistantAnswerDetails>;
export type ConversationApprovalCache = Record<string, ApprovalMetadata>;

// --- Memory and health -----------------------------------------------------

export type MemorySettings = Schemas["MemorySettingsResponse"];
export type MemoryItem = Schemas["MemoryItemResponse"];
export type MemoryKind = Schemas["UserMemoryKindEnum"];
export type CreateMemoryBody = Schemas["CreateMemoryRequest"];
export type UpdateMemoryBody = Schemas["UpdateMemoryRequest"];

export type HealthStatus = Schemas["HealthResponse"];
