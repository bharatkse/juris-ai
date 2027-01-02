import { apiFetch, jsonRequest } from "@/lib/api/client";
import { AGENT_REQUEST_TIMEOUT_MS } from "@/lib/api/timeouts";
import type {
  ApprovalDecision,
  ApprovalDecisionResponse,
  ApprovalDraft,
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

export async function retryApprovalResume(
  approvalId: string,
): Promise<ApprovalDecisionResponse> {
  return apiFetch<ApprovalDecisionResponse>(
    `/api/backend/approvals/${encodeURIComponent(approvalId)}/resume`,
    { method: "POST", timeoutMs: AGENT_REQUEST_TIMEOUT_MS },
  );
}
