import { apiFetch, jsonRequest } from "@/lib/api/client";
import { AGENT_REQUEST_TIMEOUT_MS } from "@/lib/api/timeouts";
import type {
  ApprovalDecision,
  ApprovalDecisionResponse,
  ApprovalMetadata,
} from "@/types/api";

export interface ApprovalDecisionInput {
  approvalId: string;
  decision: ApprovalDecision;
  decisionReason?: string;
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
          ...(input.editedPayload
            ? { edited_payload: input.editedPayload }
            : {}),
        },
        { method: "POST" },
      ),
    },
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

export function approvalToolPayload(approval: ApprovalMetadata): unknown {
  if (approval.payload != null) return approval.payload;
  if (approval.action != null) return approval.action;
  return null;
}
