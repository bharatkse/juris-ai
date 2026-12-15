/** Fixed fixtures for the layout suite: one user, five chats, one matter, one document. */

import type { MessageResponse } from "../../src/types/api";

export const NOW = new Date("2026-09-15T12:00:00Z");

export const user = {
  id: "u1",
  email: "researcher@example.com",
  first_name: "Asha",
  last_name: "Rao",
  gender: null,
  phone_number: null,
  date_of_birth: null,
  created_at: "2026-09-01T09:00:00Z",
  updated_at: "2026-09-15T10:00:00Z",
};

const base = {
  user_id: user.id,
  is_active: true,
  memory_disabled: false,
  created_at: "2026-09-01T09:00:00Z",
};

export const conversations = (
  [
    ["t1", "Article 21 research", "2026-09-15T10:00:00Z"],
    [
      "t2",
      "Whether a delayed departmental inquiry under Article 311 can proceed after superannuation of the employee",
      "2026-09-15T08:00:00Z",
    ],
    ["t3", "Contract review notes", "2026-09-14T18:00:00Z"],
    ["t4", "Authority under Article 14", "2026-09-12T10:00:00Z"],
    ["t5", "Consumer complaint draft", "2026-08-10T11:00:00Z"],
  ] as const
).map(([id, title, updated_at]) => ({ ...base, id, title, updated_at }));

// Shaped as the API sends a message (MessageResponse): citations and
// sources are top-level; the web folds them into metadata.
const message = (
  id: string,
  role: "user" | "assistant",
  content: string,
  extra: Partial<Pick<MessageResponse, "metadata" | "citations" | "sources">> = {},
) =>
  ({
    id,
    conversation_id: "t1",
    role,
    status: "complete",
    content,
    metadata: {},
    citations: [],
    sources: [],
    created_at: "2026-09-15T10:00:00Z",
    ...extra,
  }) satisfies MessageResponse;

export const messages = [
  message("m1", "user", "Explain Article 21."),
  message(
    "m2",
    "assistant",
    "Article 21 protects **life and personal liberty**. See `article_21_of_the_constitution_of_india_and_its_interpretation_by_the_supreme_court` for the long form.\n\n```\nlong code line long code line long code line long code line long code line long code line long code line\n```",
    {
      metadata: { usage: { total_tokens: 842, latency_ms: 1200 } },
      citations: [
        {
          title: "Constitution of India",
          source: "Article 21",
          reference: "Art. 21",
          snippet: "No person shall be deprived of his life or personal liberty…",
        },
      ],
      sources: [
        { title: "Constitution of India", uri: "https://example.org/coi", type: "statute" },
      ],
    },
  ),
];

export const memoryItem = {
  id: "mem1",
  kind: "preference",
  content: "Prefers Indian Constitution citations",
  status: "active",
  confidence: 0.9,
  source_conversation_id: "t1",
  last_used_at: "2026-09-14T10:00:00Z",
  expires_at: null,
  created_at: "2026-09-10T10:00:00Z",
};

const setting = (key: string, value: unknown, extra: Record<string, unknown> = {}) => ({
  key,
  value,
  default_value: value,
  value_type: typeof value === "boolean" ? "bool" : "string",
  description: `${key} description`,
  source: "default",
  requires_restart: false,
  locked: false,
  version: 0,
  is_secret: false,
  choices: [],
  ...extra,
});

export const adminSettings = [
  setting("rag.enabled", true),
  setting("routing.provider", "default", { value_type: "enum", choices: ["default", "local"] }),
  setting("llm.local.model", "qwen3:8b", { locked: true }),
  // Settings → Models ("What users can choose"); the System page doesn't list them.
  setting("llm.user_overrides_enabled", true, { source: "db", version: 1 }),
  setting("llm.user_api_keys_enabled", false),
  setting(
    "llm.user_allowed_models",
    { groq: ["llama-3.3-70b-versatile", "openai/gpt-oss-120b"] },
    { value_type: "model_allowlist", source: "db", version: 2 },
  ),
];

/** `/me/usage`: under 80% of the daily limit, so no composer notice. */
export const myUsage = {
  daily: { used: 42_000, limit: 200_000, resets_at: "2026-09-15T18:30:00Z" },
  weekly: { used: 310_000, limit: 1_000_000, resets_at: "2026-09-20T18:30:00Z" },
  today_queries: [
    {
      request_id: "req-layout-1",
      conversation_id: "t1",
      total_tokens: 5_200,
      quota_tokens: 4_100,
      by_model: { "groq/llama": 4_100, "local/qwen3:8b": 1_100 },
      created_at: "2026-09-15T11:20:00Z",
    },
  ],
  today_query_count: 1,
};

export const quotaSettings = {
  limits: [
    { role: "member", daily_tokens: 200_000, weekly_tokens: 1_000_000 },
    { role: "admin" },
  ],
  limits_version: 1,
  user_overrides: [{ user_id: "u2", quota_window: "weekly", limit: 2_000_000 }],
  user_overrides_version: 1,
  locked: false,
};

export const userUsage = {
  items: [
    {
      user_id: "u1",
      email: "researcher@example.com",
      role: "member",
      quota_window: "daily",
      window_start: "2026-09-15",
      tokens_used: 42_000,
      limit: 200_000,
    },
  ],
  pagination: { offset: 0, limit: 20, total: 1, has_more: false },
};

/** Settings → Models: the defaults, shared keys and users' keys (admin). */
export const llmSettings = {
  routing: {
    provider: "local",
    model: "qwen3:8b",
    temperature: null,
    max_tokens: null,
    reasoning_effort: null,
    source: "env",
    locked: false,
    version: 0,
    updated_at: null,
  },
  query: {
    provider: "groq",
    model: "openai/gpt-oss-120b",
    temperature: 0.2,
    max_tokens: null,
    reasoning_effort: "medium",
    source: "db",
    locked: false,
    version: 3,
    updated_at: "2026-09-15T09:00:00Z",
  },
  providers: [
    {
      provider: "local",
      configured: true,
      models: [{ id: "qwen3:8b", reasoning: true, supports_reasoning_effort: false }],
    },
    {
      provider: "groq",
      configured: true,
      models: [
        { id: "llama-3.3-70b-versatile", reasoning: false, supports_reasoning_effort: false },
        { id: "openai/gpt-oss-120b", reasoning: true, supports_reasoning_effort: true },
      ],
    },
    {
      provider: "xai",
      configured: false,
      models: [{ id: "grok-4.7", reasoning: true, supports_reasoning_effort: false }],
    },
  ],
};

export const providerCredentials = [
  {
    provider: "groq",
    configured: true,
    source: "db",
    fingerprint: "a1b2",
    updated_at: "2026-09-15T09:00:00Z",
    version: 2,
  },
  {
    provider: "xai",
    configured: false,
    source: "none",
    fingerprint: null,
    updated_at: null,
    version: 0,
  },
];

export const userProviderKeys = {
  items: [
    {
      user_id: "user_with_a_deliberately_long_identifier_0123456789",
      email: "a.very.long.email.address.for.wrapping@example-law-chambers.in",
      provider: "xai",
      api_key_fingerprint: "9f3c",
      updated_at: "2026-09-14T09:00:00Z",
    },
  ],
  pagination: { offset: 0, limit: 20, total: 1, has_more: false },
};

export const capabilities = {
  rag: "enabled",
  routing_provider: "default",
  answer_provider: "groq",
  memory: true,
  can_manage_settings: true,
  llm_user_overrides: false,
  llm_user_api_keys: false,
  llm_key_storage_configured: true,
};

const seededAt = "2026-09-15T09:00:00Z";

/** Device-local stores (`juris:{uid}:{feature}`), version-1 envelopes. */
export const localStores = {
  matters: [
    {
      id: "p1",
      name: "Service law matters with a deliberately long matter name for truncation",
      description: "Disciplinary inquiries",
      instructions: "",
      conversation_ids: ["t1"],
      document_ids: ["doc1"],
      created_at: seededAt,
      updated_at: seededAt,
    },
  ],
  documents: [
    {
      id: "doc1",
      name: "Central Civil Services (Conduct) Rules 1964.pdf",
      mime: "application/pdf",
      size: 245_760,
      created_at: seededAt,
      status: "ready",
    },
  ],
};
