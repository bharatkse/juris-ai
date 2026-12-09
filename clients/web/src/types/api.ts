export interface User {
  id: string;
  email: string;
  first_name: string | null;
  last_name: string | null;
  gender: "male" | "female" | "other" | null;
  phone_number: string | null;
  date_of_birth: string | null;
  created_at: string;
  updated_at: string;
}

export interface AuthResult {
  authenticated: boolean;
  user?: User;
}

export interface Pagination {
  offset: number;
  limit: number;
  total: number;
  has_more: boolean;
}

export interface Paginated<T> {
  items: T[];
  pagination: Pagination;
}

export interface Conversation {
  id: string;
  user_id: string;
  title: string;
  is_active: boolean;
  memory_disabled: boolean;
  created_at: string;
  updated_at: string;
}

export type ConversationRole = "user" | "assistant" | "system" | "tool";

export type ApprovalStatus =
  "waiting" | "approved" | "rejected" | "edited" | "expired";

export interface ApprovalMetadata {
  approval_id: string;
  status: ApprovalStatus;
  expires_at?: string;
  agent_action_id?: string;
  requested_by?: string;
  created_at?: string;
  payload?: Record<string, unknown> | null;
  action?: Record<string, unknown> | null;
  resume_status?: string | null;
}

export type ApprovalDecision = "approve" | "reject" | "edit";

export interface ApprovalResponse {
  approval_id: string;
  agent_action_id: string;
  requested_by: string;
  status: ApprovalStatus;
  created_at: string;
  expires_at: string;
}

export interface ApprovalDecisionResponse extends ApprovalResponse {
  resume_status?: string | null;
}

export interface Citation {
  title: string;
  source: string;
  reference?: string | null;
  page?: number | null;
  snippet?: string | null;
}

export interface Source {
  title: string;
  uri?: string | null;
  type?: string | null;
}

export interface Usage {
  provider?: string | null;
  model?: string | null;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  latency_ms?: number | null;
}

export interface ResponseMetadata {
  agents: string[];
  workflow?: string | null;
  approval?: ApprovalMetadata | null;
  [key: string]: unknown;
}

export interface MessageMetadata {
  agents?: string[];
  workflow?: string | null;
  approval?: ApprovalMetadata | null;
  citations?: Citation[];
  sources?: Source[];
  usage?: Usage;
  attachments?: Array<{ name: string; size?: number; type?: string }>;
  [key: string]: unknown;
}

/**
 * `complete` for user messages and finished answers; an answer is
 * `streaming` while its turn runs, `failed`/`cancelled` (empty content,
 * with `error_code`) when the turn did not finish.
 */
export type MessageStatus = "streaming" | "complete" | "failed" | "cancelled";

export interface Message {
  id: string;
  conversation_id: string;
  parent_message_id: string | null;
  role: ConversationRole;
  status: MessageStatus;
  error_code?: string | null;
  content: string;
  metadata: MessageMetadata;
  created_at: string;
}

export interface AIResponse {
  content: string;
  citations: Citation[];
  sources: Source[];
  usage: Usage;
  metadata: ResponseMetadata;
}

export interface ChatResponse {
  conversation_id: string;
  response: AIResponse;
  user_message: Message;
  assistant_message: Message;
}

export interface ChatStreamLifecycleMetadata {
  /** working (progress), streaming (answer slice), provisional (draft). */
  status: string;
  phase?: string | null;
  /** delta: append to the draft; snapshot: replace it. */
  mode?: "delta" | "snapshot" | null;
  [key: string]: unknown;
}

export type ChatStreamCorrectionReason =
  "answer_replaced" | "redacted" | "blocked" | "no_answer" | "revising";

export interface ChatStreamCorrection {
  /** Replaces everything shown so far (empty while revising). */
  content: string;
  is_final: false;
  metadata: {
    status: "corrected";
    mode: "snapshot";
    reason: string;
    [key: string]: unknown;
  };
}

export interface ChatStreamMessage {
  content: string;
  is_final: false;
  metadata: ChatStreamLifecycleMetadata;
}

export interface ChatStreamCompleteMetadata {
  status: "complete";
  citations: Citation[];
  sources: Source[];
  usage: Usage;
  response_metadata: ResponseMetadata;
  approval?: ApprovalMetadata | null;
  conversation_id: string;
  user_message_id: string;
  assistant_message_id: string;
  [key: string]: unknown;
}

export interface ChatStreamComplete {
  content: string;
  is_final: true;
  metadata: ChatStreamCompleteMetadata;
}

export interface AssistantAnswerDetails {
  citations: Citation[];
  sources: Source[];
  usage?: Usage;
}

export type ConversationAnswerCache = Record<string, AssistantAnswerDetails>;
export type ConversationApprovalCache = Record<string, ApprovalMetadata>;

export interface UpdateProfileInput {
  first_name: string | null;
  last_name: string | null;
  phone_number: string | null;
  date_of_birth: string | null;
  gender: User["gender"];
}

export interface MemorySettings {
  enabled: boolean;
  consent_updated_at?: string | null;
}

export interface MemoryItem {
  id: string;
  kind: string;
  content: string;
  status: string;
  confidence: number;
  source_conversation_id?: string | null;
  last_used_at: string;
  expires_at?: string | null;
  created_at: string;
}

export interface HealthStatus {
  status: string;
  service?: string;
  version?: string;
  environment?: string;
}
