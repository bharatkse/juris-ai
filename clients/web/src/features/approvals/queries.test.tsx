// @vitest-environment jsdom

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useApprovalResume } from "@/features/approvals/queries";
import {
  flattenConversationMessages,
  useConversationHistory,
} from "@/features/conversations/queries";
import type { ApprovalMetadata } from "@/types/api";

const CONVERSATION = "conv_1";

/** The approval as the API has it now, and what /resume answers. */
let stored: Partial<ApprovalMetadata>;
let resume: () => Response;
let requests: string[];

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });

beforeEach(() => {
  requests = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      requests.push(`${init?.method ?? "GET"} ${url}`);
      if (/\/(?:resume|renew)$/u.test(url)) return resume();
      return json({
        success: true,
        data: {
          items: [
            {
              id: "msg_1",
              conversation_id: CONVERSATION,
              role: "assistant",
              status: "complete",
              content: "This needs your approval.",
              citations: [],
              sources: [],
              metadata: {
                approval: {
                  approval_id: "appr_1",
                  status: "approved",
                  expires_at: new Date(Date.now() + 60_000).toISOString(),
                  ...stored,
                },
              },
              created_at: "2026-09-15T10:00:00Z",
            },
          ],
          pagination: { offset: 0, limit: 100, total: 1, has_more: false },
        },
      });
    }),
  );
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function setup() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const { result } = renderHook(
    () => ({
      history: useConversationHistory(CONVERSATION),
      resume: useApprovalResume(CONVERSATION),
    }),
    { wrapper },
  );
  const outcome = () =>
    flattenConversationMessages(result.current.history.data)[0]?.metadata
      .approval?.send_outcome;
  return { result, outcome };
}

describe("an approval that is being carried out", () => {
  it("is refreshed until it settles, also from unknown to sent", async () => {
    vi.useFakeTimers();
    stored = { send_outcome: "sending", resume_status: "in_progress" };
    const { outcome } = setup();
    await act(() => vi.advanceTimersByTimeAsync(10));
    expect(outcome()).toBe("sending");

    stored = { send_outcome: "unknown", resume_status: "failed" };
    await act(() => vi.advanceTimersByTimeAsync(3_100));
    expect(outcome()).toBe("unknown");

    stored = { send_outcome: "sent", resume_status: "completed" };
    await act(() => vi.advanceTimersByTimeAsync(15_100));
    expect(outcome()).toBe("sent");

    const settled = requests.length;
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(requests).toHaveLength(settled);
  });
});

describe("retrying", () => {
  it("sends no force parameter, and a refusal reloads the card", async () => {
    stored = { send_outcome: "not_sent", can_retry: true };
    resume = () => {
      stored = { send_outcome: "unknown", can_retry: false };
      return json(
        {
          success: false,
          error: { code: "APPROVAL_OUTCOME_UNKNOWN", message: "May be sent." },
        },
        409,
      );
    };
    const { result, outcome } = setup();
    await waitFor(() => expect(outcome()).toBe("not_sent"));

    await act(async () => {
      await result.current.resume
        .mutateAsync({ approvalId: "appr_1", step: { kind: "retry" } })
        .catch(() => undefined);
    });

    await waitFor(() => expect(outcome()).toBe("unknown"));
    expect(requests).toContain("POST /api/backend/approvals/appr_1/resume");
  });

  it("waits longer than an approved send and its answer may take", async () => {
    stored = { send_outcome: "not_sent", can_retry: true };
    resume = () => json({ success: true, data: { approval_id: "appr_1" } });
    const timeout = vi.spyOn(AbortSignal, "timeout");
    const { result, outcome } = setup();
    await waitFor(() => expect(outcome()).toBe("not_sent"));
    timeout.mockClear();

    await act(async () => {
      await result.current.resume.mutateAsync({ approvalId: "appr_1", step: { kind: "retry" } });
    });

    expect(timeout.mock.calls[0]).toEqual([600_000]);
    timeout.mockRestore();
  });

  it("drops the reason of an earlier try", async () => {
    stored = {
      send_outcome: "not_sent",
      can_retry: true,
      not_sent_reason: "sends_blocked",
    };
    resume = () => {
      vi.mocked(fetch).mockImplementation(() => new Promise(() => undefined));
      return json({
        success: true,
        data: { approval_id: "appr_1", status: "approved", send_outcome: "sent" },
      });
    };
    const { result, outcome } = setup();
    await waitFor(() => expect(outcome()).toBe("not_sent"));

    await act(async () => {
      await result.current.resume.mutateAsync({ approvalId: "appr_1", step: { kind: "retry" } });
    });

    await waitFor(() => expect(outcome()).toBe("sent"));
    const [message] = flattenConversationMessages(result.current.history.data);
    expect(message?.metadata.approval?.not_sent_reason).toBeNull();
  });

  it("shows the answer at once, before the messages are reloaded", async () => {
    stored = { send_outcome: "not_sent", can_retry: true };
    resume = () => {
      vi.mocked(fetch).mockImplementation(() => new Promise(() => undefined));
      return json({
        success: true,
        data: {
          approval_id: "appr_1",
          agent_action_id: "actn_1",
          requested_by: "user_1",
          status: "approved",
          created_at: "2026-09-15T10:00:00Z",
          expires_at: "2026-09-15T10:15:00Z",
          resume_status: "completed",
          send_outcome: "sent",
          can_retry: false,
        },
      });
    };
    const { result, outcome } = setup();
    await waitFor(() => expect(outcome()).toBe("not_sent"));

    await act(async () => {
      await result.current.resume.mutateAsync({ approvalId: "appr_1", step: { kind: "retry" } });
    });

    // React Query tells the card in a timer of its own. The reload can't be
    // what shows it: the stubbed fetch above never answers.
    await waitFor(() => expect(outcome()).toBe("sent"));
  });

  it("puts a renewed approval on the same card", async () => {
    stored = { send_outcome: "not_sent", can_renew: true };
    resume = () => {
      vi.mocked(fetch).mockImplementation(() => new Promise(() => undefined));
      return json({
        success: true,
        data: { approval_id: "appr_2", status: "waiting" },
      });
    };
    const { result, outcome } = setup();
    await waitFor(() => expect(outcome()).toBe("not_sent"));

    await act(async () => {
      await result.current.resume.mutateAsync({
        approvalId: "appr_1",
        step: { kind: "renew" },
      });
    });

    await waitFor(() => {
      const [message] = flattenConversationMessages(result.current.history.data);
      expect(message?.metadata.approval).toMatchObject({
        approval_id: "appr_2",
        status: "waiting",
      });
      expect(message?.metadata.approval?.send_outcome).toBeUndefined();
    });
  });
});
