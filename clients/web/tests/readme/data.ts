/**
 * Fictional data for the README screenshots (`make readme-screenshots`).
 *
 * Realistic but invented: no real people, clients, case names or case
 * numbers. Legal text is quoted only from public Indian statutes.
 */

import type { MessageResponse } from "../../src/types/api";
import type { Dataset } from "../layout/fixtures";

const NOW = new Date("2026-11-20T11:30:00Z");

const user = {
  id: "u1",
  email: "priya.menon@example.com",
  first_name: "Priya",
  last_name: "Menon",
  gender: null,
  phone_number: null,
  date_of_birth: null,
  created_at: "2026-10-01T09:00:00Z",
  updated_at: "2026-11-20T10:00:00Z",
};

const base = {
  user_id: user.id,
  is_active: true,
  memory_disabled: false,
  created_at: "2026-10-01T09:00:00Z",
};

const conversations = (
  [
    ["c1", "Article 21 and fair procedure", "2026-11-20T11:00:00Z"],
    ["c2", "Time limits for a consumer complaint", "2026-11-20T09:40:00Z"],
    ["c3", "Notice period in the draft lease", "2026-11-19T16:10:00Z"],
    ["c4", "Charge sheet in a departmental inquiry", "2026-11-18T12:20:00Z"],
    ["c5", "Reasonable security practices under the IT Act", "2026-11-15T10:05:00Z"],
    ["c6", "Equality before law – Article 14", "2026-11-08T14:30:00Z"],
    ["c7", "Stamp duty on a lease renewal", "2026-11-06T10:15:00Z"],
    ["c8", "Which consumer commission has jurisdiction", "2026-11-05T15:45:00Z"],
    ["c9", "Steps after a personal data breach", "2026-11-03T09:20:00Z"],
  ] as const
).map(([id, title, updated_at]) => ({ ...base, id, title, updated_at }));

const message = (
  conversationId: string,
  id: string,
  role: "user" | "assistant",
  content: string,
  extra: Partial<
    Pick<MessageResponse, "metadata" | "citations" | "sources" | "answer_basis">
  > = {},
) =>
  ({
    id,
    conversation_id: conversationId,
    role,
    status: "complete",
    content,
    metadata: {},
    citations: [],
    sources: [],
    created_at: "2026-11-20T11:00:00Z",
    ...extra,
  }) satisfies MessageResponse;

const citedAnswer = [
  "Article 21 says that **no person shall be deprived of life or personal liberty except according to procedure established by law**.",
  "",
  "Two points follow from the text:",
  "",
  "1. **It applies to every person**, not only to citizens.",
  "2. **Liberty can be restricted only through a law** that lays down a procedure. An executive order with no law behind it is not enough.",
  "",
  "Article 21A, added later, extends this to education: the State must provide free and compulsory education to all children aged six to fourteen.",
  "",
  "Read Article 21 together with Articles 14 and 19 when you assess whether a procedure is fair, just and reasonable.",
].join("\n");

const generalAnswer = [
  "A consumer complaint is usually decided within a few months, but timelines vary widely between commissions.",
  "",
  "- **Filing:** a complaint is generally filed within two years of the cause of action.",
  "- **Notice:** the opposite party is given time to file its reply after notice is served.",
  "- **Hearing:** the commission aims to decide complaints quickly, though adjournments often extend this.",
  "",
  "Check the current rules and the commission's own practice before advising a client on dates.",
].join("\n");

const messages = {
  c1: [
    message("c1", "m1", "user", "What does Article 21 protect, and can the State restrict it?"),
    message("c1", "m2", "assistant", citedAnswer, {
      answer_basis: "library",
      metadata: { usage: { total_tokens: 1_284, latency_ms: 4_200 } },
      citations: [
        {
          title: "Constitution of India",
          source: "Article 21",
          reference: "Art. 21",
          snippet:
            "No person shall be deprived of his life or personal liberty except according to procedure established by law.",
        },
        {
          title: "Constitution of India",
          source: "Article 21A",
          reference: "Art. 21A",
          snippet:
            "The State shall provide free and compulsory education to all children of the age of six to fourteen years…",
        },
      ],
      sources: [
        { title: "Constitution of India", type: "statute" },
        { title: "Constitution of India", type: "statute" },
      ],
    }),
  ],
  c2: [
    message("c2", "m3", "user", "How long does a consumer complaint usually take to be decided?"),
    message("c2", "m4", "assistant", generalAnswer, {
      answer_basis: "general_knowledge",
      metadata: { usage: { total_tokens: 612, latency_ms: 2_100 } },
    }),
  ],
};

const capabilities = {
  rag: "enabled",
  routing_provider: "default",
  answer_provider: "groq",
  memory: true,
  can_manage_settings: false,
  llm_user_overrides: false,
  llm_user_api_keys: false,
  llm_key_storage_configured: true,
};

const memoryItems = [
  {
    id: "mem1",
    kind: "preference",
    content: "Prefers answers that quote the statute first",
    status: "active",
    confidence: 0.9,
    source_conversation_id: "c1",
    last_used_at: "2026-11-19T10:00:00Z",
    expires_at: null,
    created_at: "2026-11-10T10:00:00Z",
  },
  {
    id: "mem2",
    kind: "profile",
    content: "Practises mainly in service law and consumer disputes",
    status: "active",
    confidence: 0.85,
    source_conversation_id: "c4",
    last_used_at: "2026-11-18T12:00:00Z",
    expires_at: null,
    created_at: "2026-11-05T10:00:00Z",
  },
  {
    id: "mem3",
    kind: "preference",
    content: "Wants short answers with a list of next steps",
    status: "active",
    confidence: 0.8,
    source_conversation_id: "c2",
    last_used_at: "2026-11-20T09:40:00Z",
    expires_at: null,
    created_at: "2026-11-02T10:00:00Z",
  },
];

const seededAt = "2026-11-12T09:00:00Z";

const matter = (
  id: string,
  name: string,
  description: string,
  conversation_ids: string[],
  document_ids: string[],
  updated_at = seededAt,
  instructions = "",
) => ({
  id,
  name,
  description,
  instructions,
  conversation_ids,
  document_ids,
  created_at: seededAt,
  updated_at,
});

const document = (
  id: string,
  name: string,
  size: number,
  created_at: string,
  mime = "application/pdf",
) => ({ id, name, mime, size, created_at, status: "ready" });

const localStores = {
  matters: [
    matter(
      "p1",
      "Service law – disciplinary inquiry",
      "Inquiry procedure, charge sheet and natural justice",
      ["c4", "c1"],
      ["d1", "d4"],
      "2026-11-18T12:20:00Z",
      "Answer with reference to the applicable service rules and the principles of natural justice. Point out any time limit that applies to the inquiry.",
    ),
    matter(
      "p2",
      "Commercial lease renewal",
      "Notice periods, renewal clause and stamp duty",
      ["c3", "c7"],
      ["d3", "d6"],
      "2026-11-19T16:10:00Z",
    ),
    matter(
      "p3",
      "Consumer complaint – defective appliance",
      "Limitation, jurisdiction and relief",
      ["c2", "c8"],
      [],
      "2026-11-20T09:40:00Z",
    ),
    matter(
      "p4",
      "Data protection policy review",
      "Security practices for personal data",
      ["c5", "c9"],
      ["d2", "d7"],
    ),
  ],
  documents: [
    document("d1", "Constitution of India.pdf", 1_942_118, "2026-11-12T09:00:00Z"),
    document("d2", "Information Technology Act 2000.pdf", 612_430, "2026-11-12T09:05:00Z"),
    document(
      "d3",
      "Draft lease – renewal clause.docx",
      48_210,
      "2026-11-19T15:50:00Z",
      "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ),
    document("d4", "Inquiry procedure – research notes.pdf", 214_906, "2026-11-18T12:00:00Z"),
    document("d5", "Consumer Protection Act 2019.pdf", 802_551, "2026-11-20T09:30:00Z"),
    document("d6", "Lease – current term.pdf", 156_332, "2026-11-06T10:00:00Z"),
    document(
      "d7",
      "Data protection policy – draft.docx",
      38_904,
      "2026-11-03T09:00:00Z",
      "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ),
  ],
};

export const readmeDataset: Dataset = {
  now: NOW,
  user,
  conversations,
  messages,
  capabilities,
  memoryItems,
  adminSettings: [],
  localStores,
};
