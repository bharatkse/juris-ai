"use client";

import {
  useMutation,
  useQueryClient,
  type InfiniteData,
} from "@tanstack/react-query";

import {
  decideApproval,
  retryApprovalResume,
  type ApprovalDecisionInput,
} from "@/features/approvals/api";
import { conversationKeys } from "@/features/conversations/queries";
import { recordTurnUsage } from "@/features/usage/queries";
import { ApiError } from "@/lib/api/errors";
import type {
  ApprovalDecisionResponse,
  ApprovalMetadata,
  ConversationApprovalCache,
  Message,
  Paginated,
} from "@/types/api";

function approvalMetadata(approval: ApprovalDecisionResponse): ApprovalMetadata {
  return {
    approval_id: approval.approval_id,
    agent_action_id: approval.agent_action_id,
    requested_by: approval.requested_by,
    status: approval.status,
    created_at: approval.created_at,
    expires_at: approval.expires_at,
    resume_status: approval.resume_status,
    send_outcome: approval.send_outcome,
    can_retry: approval.can_retry,
    // Also when absent: an earlier reason no longer holds.
    not_sent_reason: approval.not_sent_reason ?? null,
    retry_at: approval.retry_at ?? null,
  };
}

function writeApproval(
  queryClient: ReturnType<typeof useQueryClient>,
  conversationId: string,
  metadata: ApprovalMetadata,
) {
  queryClient.setQueryData<ConversationApprovalCache>(
    conversationKeys.approvals(conversationId),
    (current = {}) => ({
      ...current,
      [metadata.approval_id]: metadata,
    }),
  );
  // Also on the loaded messages, whose own state is what a card shows once
  // the approval is decided.
  queryClient.setQueryData<InfiniteData<Paginated<Message>>>(
    conversationKeys.history(conversationId),
    (history) =>
      history && {
        ...history,
        pages: history.pages.map((page) => ({
          ...page,
          items: page.items.map((message) =>
            message.metadata.approval?.approval_id === metadata.approval_id
              ? {
                  ...message,
                  metadata: {
                    ...message.metadata,
                    approval: { ...message.metadata.approval, ...metadata },
                  },
                }
              : message,
          ),
        })),
      },
  );
  refreshHistory(queryClient, conversationId);
}

function refreshHistory(
  queryClient: ReturnType<typeof useQueryClient>,
  conversationId: string,
) {
  void queryClient.invalidateQueries({
    queryKey: conversationKeys.history(conversationId),
  });
}

export function useApprovalDecision(conversationId: string) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (input: ApprovalDecisionInput) => decideApproval(input),
    onSuccess: (response) => {
      writeApproval(queryClient, conversationId, approvalMetadata(response));
      // A decision that resumed the paused turn spent tokens on it.
      if (response.resume_status) {
        recordTurnUsage(queryClient, response.usage_warning);
      }
    },
    onError: (error, input) => {
      if (
        error instanceof ApiError &&
        (error.code.includes("EXPIRED") || /expired/iu.test(error.message))
      ) {
        queryClient.setQueryData<ConversationApprovalCache>(
          conversationKeys.approvals(conversationId),
          (current = {}) => ({
            ...current,
            [input.approvalId]: {
              ...current[input.approvalId],
              approval_id: input.approvalId,
              status: "expired",
            },
          }),
        );
      }
      // The decision may have been recorded although its answer got lost.
      refreshHistory(queryClient, conversationId);
    },
  });
}

export function useApprovalResume(conversationId: string) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: ({ approvalId }: { approvalId: string }) =>
      retryApprovalResume(approvalId),
    onSuccess: (response) => {
      writeApproval(queryClient, conversationId, approvalMetadata(response));
      // A decision that resumed the paused turn spent tokens on it.
      if (response.resume_status) {
        recordTurnUsage(queryClient, response.usage_warning);
      }
    },
    // A refusal means the card is out of date.
    onError: () => refreshHistory(queryClient, conversationId),
  });
}
