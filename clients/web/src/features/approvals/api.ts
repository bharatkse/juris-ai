import { apiFetch, jsonRequest } from "@/lib/api/client";
import { AGENT_REQUEST_TIMEOUT_MS } from "@/lib/api/timeouts";
import type {
  ApprovalDecision,
  ApprovalDecisionResponse,
  ApprovalDraft,
  ApprovalQuestion,
} from "@/types/api";

export interface ApprovalDecisionInput {
  approvalId: string;
  decision: ApprovalDecision;
  decisionReason?: string;
  /** Of the message that was shown; approving or editing needs it. */
  draftFingerprint?: string;
  editedPayload?: Record<string, unknown>;
}

export async function decideApproval(
  input: ApprovalDecisionInput,
): Promise<ApprovalDecisionResponse> {
  return apiFetch<ApprovalDecisionResponse>(
    `/api/backend/approvals/${encodeURIComponent(input.approvalId)}`,
    {
      timeoutMs: AGENT_REQUEST_TIMEOUT_MS,
      ...jsonRequest(
        {
          decision: input.decision,
          ...(input.decisionReason
            ? { decision_reason: input.decisionReason }
            : {}),
          ...(input.draftFingerprint
            ? { draft_fingerprint: input.draftFingerprint }
            : {}),
          ...(input.editedPayload
            ? { edited_payload: input.editedPayload }
            : {}),
        },
        { method: "POST" },
      ),
    },
  );
}

export function getApprovalDraft(
  approvalId: string,
  signal?: AbortSignal,
): Promise<ApprovalDraft> {
  return apiFetch<ApprovalDraft>(
    `/api/backend/approvals/${encodeURIComponent(approvalId)}/draft`,
    { signal, cache: "no-store" },
  );
}

/** Google's question about an approved email; only how it ended once it's answered. */
export function getGoogleQuestion(
  approvalId: string,
  signal?: AbortSignal,
): Promise<ApprovalQuestion> {
  return apiFetch<ApprovalQuestion>(
    `/api/backend/approvals/${encodeURIComponent(approvalId)}/confirmation`,
    { signal, cache: "no-store" },
  );
}

/** What can still be done with an approval that was decided. */
export type ApprovalStep =
  /** Finish what stopped, or ask how a send ended. */
  | { kind: "retry" }
  /** The user's own answer to Google's question. */
  | { kind: "answer"; allow: boolean }
  /** Review an unsent message again, with a new approval. */
  | { kind: "renew" };

const STEP_PATHS = {
  retry: "resume",
  answer: "confirmation",
  renew: "renew",
} as const;

export async function continueApproval(
  approvalId: string,
  step: ApprovalStep,
): Promise<ApprovalDecisionResponse> {
  return apiFetch<ApprovalDecisionResponse>(
    `/api/backend/approvals/${encodeURIComponent(approvalId)}/${STEP_PATHS[step.kind]}`,
    {
      timeoutMs: AGENT_REQUEST_TIMEOUT_MS,
      ...(step.kind === "answer"
        ? jsonRequest({ allow: step.allow }, { method: "POST" })
        : { method: "POST" }),
    },
  );
}
