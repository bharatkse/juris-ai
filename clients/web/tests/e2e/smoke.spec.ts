import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import type { Page, Route } from "@playwright/test";

import { expect, test } from "../support/api-guard";
import type {
  ChatStreamComplete,
  ChatStreamMessage,
  MessageResponse,
} from "../../src/types/api";

const user = {
  id: "user_e2e",
  email: "researcher@example.com",
  first_name: "Legal",
  last_name: "Researcher",
  gender: null,
  phone_number: null,
  date_of_birth: null,
  created_at: "2026-09-15T10:00:00Z",
  updated_at: "2026-09-15T10:00:00Z",
};

const conversation = {
  id: "conv_e2e",
  user_id: user.id,
  title: "Article 21 research",
  is_active: true,
  memory_disabled: false,
  created_at: "2026-09-15T10:00:00Z",
  updated_at: "2026-09-15T10:00:00Z",
};

function envelope(data: unknown) {
  return JSON.stringify({ success: true, data, metadata: {} });
}

async function fulfillJson(route: Route, data: unknown, status = 200) {
  await route.fulfill({
    status,
    contentType: "application/json",
    body: envelope(data),
  });
}

async function authenticate(page: Page) {
  await page.context().addCookies([
    {
      name: "juris_access_token",
      value: "e2e-access-token",
      domain: "127.0.0.1",
      path: "/",
      httpOnly: true,
      sameSite: "Lax",
    },
  ]);
  await page.route("**/api/auth/me", (route) => fulfillJson(route, user));
}

/** `/me/usage` with no limits: the composer shows no usage notice. */
const unlimitedUsage = {
  daily: { used: 0, resets_at: "2099-01-01T00:00:00Z" },
  weekly: { used: 0, resets_at: "2099-01-05T00:00:00Z" },
  today_queries: [],
  today_query_count: 0,
};

function conversationPage(items: (typeof conversation)[] = []) {
  return {
    items,
    pagination: {
      offset: 0,
      limit: 20,
      total: items.length,
      has_more: false,
    },
  };
}

function messagePage(items: MessageResponse[]) {
  return {
    items,
    pagination: {
      offset: 0,
      limit: 100,
      total: items.length,
      has_more: false,
    },
  };
}

test("login reaches the authenticated workspace", async ({ page }) => {
  await page.route("**/api/auth/login", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      headers: {
        "set-cookie":
          "juris_access_token=e2e-access-token; Path=/; HttpOnly; SameSite=Lax",
      },
      body: envelope({ authenticated: true }),
    });
  });
  await page.route("**/api/auth/me", (route) => fulfillJson(route, user));
  await page.route("**/api/backend/conversations**", (route) =>
    fulfillJson(route, conversationPage()),
  );
  await page.route("**/api/backend/me/usage", (route) =>
    fulfillJson(route, unlimitedUsage),
  );
  // The composer asks whether users may pick their model.
  await page.route("**/api/backend/capabilities", (route) =>
    fulfillJson(route, {
      rag: "enabled",
      routing_provider: "default",
      answer_provider: "groq",
      memory: true,
      can_manage_settings: false,
      llm_user_overrides: false,
      conversation_purge_days: 30,
    }),
  );

  await page.goto("/login");
  await page.getByLabel("Email").fill(user.email);
  await page.getByLabel("Password").fill("correct-horse-battery-staple");
  await page.getByRole("button", { name: "Sign in" }).click();

  await expect(page).toHaveURL(/\/app$/u, { timeout: 15_000 });
  await expect(
    page.getByRole("heading", { name: "What do you want to work on?" }),
  ).toBeVisible();
});

test("creates a thread, sends chat, and opens real citations", async ({
  page,
}) => {
  await authenticate(page);
  let created = false;
  let messages: MessageResponse[] = [];

  await page.route("**/api/backend/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace("/api/backend", "");

    if (path === "/conversations" && request.method() === "POST") {
      created = true;
      await fulfillJson(route, conversation, 201);
      return;
    }
    if (path === "/conversations" && request.method() === "GET") {
      await fulfillJson(route, conversationPage(created ? [conversation] : []));
      return;
    }
    if (
      path === `/conversations/${conversation.id}` &&
      request.method() === "PATCH"
    ) {
      await fulfillJson(route, {
        ...conversation,
        title: "Fundamental rights research",
      });
      return;
    }
    if (path === `/conversations/${conversation.id}`) {
      await fulfillJson(route, conversation);
      return;
    }
    if (path === `/conversations/${conversation.id}/messages`) {
      await fulfillJson(route, messagePage(messages));
      return;
    }
    if (path === "/chat/stream" && request.method() === "POST") {
      const userMessage = {
        id: "msg_user",
        conversation_id: conversation.id,
        parent_message_id: null,
        role: "user",
        status: "complete",
        content: "Explain Article 21",
        metadata: {},
        citations: [],
        sources: [],
        created_at: "2026-09-15T10:01:00Z",
      } satisfies MessageResponse;
      const assistantMessage = {
        id: "msg_assistant",
        conversation_id: conversation.id,
        parent_message_id: userMessage.id,
        role: "assistant",
        status: "complete",
        content: "**Article 21** protects life and personal liberty.",
        metadata: { agents: ["legal"] },
        citations: [],
        sources: [],
        created_at: "2026-09-15T10:01:01Z",
      } satisfies MessageResponse;
      messages = [userMessage, assistantMessage];
      const lifecycle = {
        content: "",
        is_final: false,
        metadata: {
          status: "working",
          phase: "planning_and_research",
        },
      } satisfies ChatStreamMessage;
      const completion = {
        content: assistantMessage.content,
        is_final: true,
        metadata: {
          status: "complete",
          citations: [
            {
              title: "Constitution of India",
              source: "Article 21",
              reference: "Art. 21",
              page: 12,
              snippet:
                "No person shall be deprived of his life or personal liberty.",
            },
          ],
          sources: [
            {
              title: "Constitution of India",
              uri: "https://legislative.gov.in/constitution-of-india/",
              type: "statute",
            },
          ],
          usage: {
            prompt_tokens: 20,
            completion_tokens: 30,
            total_tokens: 50,
          },
          response_metadata: {
            agents: ["legal"],
            workflow: "research",
            answered: true,
          },
          approval: null,
          conversation_id: conversation.id,
          user_message_id: userMessage.id,
          assistant_message_id: assistantMessage.id,
          user_event_id: userMessage.id,
          assistant_event_id: assistantMessage.id,
          usage_warning: null,
        },
      } satisfies ChatStreamComplete;
      await route.fulfill({
        status: 200,
        contentType: "text/event-stream",
        headers: { "x-request-id": "req-e2e-stream" },
        body: [
          `event: message\ndata: ${JSON.stringify(lifecycle)}\n\n`,
          `event: complete\ndata: ${JSON.stringify(completion)}\n\n`,
        ].join(""),
      });
      return;
    }

    await route.fulfill({ status: 404, body: "Unhandled mock route" });
  });

  await page.goto("/app");
  await page.getByRole("link", { name: "New chat" }).click();
  await expect(page).toHaveURL(/\/app$/u);
  expect(created).toBe(false);

  await page.getByLabel("Legal question").fill("Explain Article 21");
  await page.getByRole("button", { name: "Send" }).click();
  // The first visit to /app/c/[id] compiles the route under `next dev`.
  await expect(page).toHaveURL(new RegExp(`/app/c/${conversation.id}`, "u"), {
    timeout: 30_000,
  });
  expect(created).toBe(true);

  const citation = page.getByRole("button", {
    name: "Open citation 1: Constitution of India",
  });
  await expect(citation).toBeVisible();
  await citation.click();

  await expect(page.getByRole("dialog", { name: "Sources" })).toBeVisible();
  await expect(
    page.getByText(
      "No person shall be deprived of his life or personal liberty.",
    ),
  ).toBeVisible();
  await expect(page.getByRole("link", { name: "Open source" })).toHaveAttribute(
    "rel",
    "noopener noreferrer",
  );

  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog", { name: "Sources" })).toHaveCount(0);
  await expect(citation).toBeFocused();
});

test("approves an inline action and appends the resumed message", async ({
  page,
}) => {
  await authenticate(page);
  const approvalMessage = {
    id: "msg_approval",
    conversation_id: conversation.id,
    parent_message_id: null,
    role: "assistant",
    status: "complete",
    content: "I need your approval before taking this action.",
    metadata: {
      agents: ["legal"],
      approval: {
        approval_id: "approval_e2e",
        status: "waiting",
        expires_at: "2099-01-01T00:00:00Z",
      },
    },
    citations: [],
    sources: [],
    created_at: "2026-09-15T10:02:00Z",
  } satisfies MessageResponse;
  const resumedMessage = {
    id: "msg_resumed",
    conversation_id: conversation.id,
    parent_message_id: approvalMessage.id,
    role: "assistant",
    status: "complete",
    content: "The approved action completed.",
    metadata: {},
    citations: [],
    sources: [],
    created_at: "2026-09-15T10:02:02Z",
  } satisfies MessageResponse;

  let decided = false;
  let draftDown = true;
  let decision: unknown;
  await page.route("**/api/backend/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace("/api/backend", "");

    if (path === "/conversations") {
      await fulfillJson(route, conversationPage([conversation]));
      return;
    }
    if (path === `/conversations/${conversation.id}`) {
      await fulfillJson(route, conversation);
      return;
    }
    if (path === `/conversations/${conversation.id}/messages`) {
      await fulfillJson(
        route,
        messagePage(
          decided
            ? [
                {
                  ...approvalMessage,
                  metadata: {
                    ...approvalMessage.metadata,
                    approval: {
                      approval_id: "approval_e2e",
                      status: "approved",
                      expires_at: "2099-01-01T00:00:00Z",
                      resume_status: "completed",
                      send_outcome: "sent",
                      can_retry: false,
                    },
                  },
                },
                resumedMessage,
              ]
            : [approvalMessage],
        ),
      );
      return;
    }
    if (path === "/approvals/approval_e2e/draft") {
      if (draftDown) {
        await route.fulfill({ status: 503, body: "" });
        return;
      }
      await fulfillJson(route, {
        approval_id: "approval_e2e",
        tool_name: "email_send",
        route: { server: "sandbox-messaging", sandbox: true },
        fields: {
          to: "client@example.org",
          subject: "Case 84021",
          body: "Please sign.",
        },
        invalid_fields: [],
        fingerprint: "f".repeat(64),
      });
      return;
    }
    if (path === "/approvals/approval_e2e" && request.method() === "POST") {
      decided = true;
      decision = request.postDataJSON();
      await fulfillJson(route, {
        approval_id: "approval_e2e",
        agent_action_id: "action_e2e",
        requested_by: user.id,
        status: "approved",
        created_at: "2026-09-15T10:02:00Z",
        expires_at: "2099-01-01T00:00:00Z",
        resume_status: "completed",
        send_outcome: "sent",
        can_retry: false,
      });
      return;
    }

    await route.fulfill({ status: 404, body: "Unhandled mock route" });
  });

  await page.goto(`/app/c/${conversation.id}`);
  await expect(
    page.getByRole("heading", { name: "Approval required" }),
  ).toBeVisible();
  // Not before the message itself is shown.
  const approve = page.getByRole("button", { name: "Approve", exact: true });
  const loadAgain = page.getByRole("button", { name: "Load again" });
  await expect(loadAgain).toBeVisible({ timeout: 15_000 });
  await expect(approve).toBeDisabled();
  draftDown = false;
  await loadAgain.click();
  await expect(page.getByText("client@example.org")).toBeVisible();
  await expect(page.getByText("Please sign.")).toBeVisible();
  await approve.click();

  await expect(page.getByText("Approved", { exact: true })).toBeVisible();
  await expect(page.getByText("Sent.", { exact: true })).toBeVisible();
  await expect(page.getByText("The approved action completed.")).toBeVisible();
  expect(decision).toEqual({
    decision: "approve",
    draft_fingerprint: "f".repeat(64),
  });
});

test("a retry says when it failed, when its answer was lost, and when it was sent", async ({
  page,
}) => {
  await authenticate(page);
  let approval: Record<string, unknown> = {
    approval_id: "approval_retry",
    status: "approved",
    expires_at: "2099-01-01T00:00:00Z",
    resume_status: "failed",
    send_outcome: "not_sent",
    can_retry: true,
    not_sent_reason: "sends_blocked",
  };
  let tries = 0;
  await page.route("**/api/backend/**", async (route) => {
    const path = new URL(route.request().url()).pathname.replace(
      "/api/backend",
      "",
    );
    if (path === "/conversations") {
      await fulfillJson(route, conversationPage([conversation]));
      return;
    }
    if (path === `/conversations/${conversation.id}`) {
      await fulfillJson(route, conversation);
      return;
    }
    if (path === `/conversations/${conversation.id}/messages`) {
      await fulfillJson(
        route,
        messagePage([
          {
            id: "msg_retry",
            conversation_id: conversation.id,
            parent_message_id: null,
            role: "assistant",
            status: "complete",
            content: "I need your approval before taking this action.",
            metadata: { approval },
            citations: [],
            sources: [],
            created_at: "2026-09-15T10:02:00Z",
          } as MessageResponse,
        ]),
      );
      return;
    }
    if (path === "/approvals/approval_retry/resume") {
      tries += 1;
      if (tries === 2) {
        await route.abort("connectionreset");
        return;
      }
      if (tries === 3) {
        approval = {
          ...approval,
          resume_status: "completed",
          send_outcome: "sent",
          can_retry: false,
          not_sent_reason: null,
        };
      }
      await fulfillJson(route, {
        agent_action_id: "action_retry",
        requested_by: user.id,
        created_at: "2026-09-15T10:02:00Z",
        ...approval,
      });
      return;
    }
    await route.fulfill({ status: 404, body: "Unhandled mock route" });
  });

  await page.goto(`/app/c/${conversation.id}`);
  const card = page.getByRole("status").filter({ hasText: "Approved" });
  const retry = card.getByRole("button", { name: "Retry" });
  await expect(card).toContainText("an administrator has paused sending");
  await expect(card.getByRole("alert")).toHaveCount(0);

  await retry.click();
  await expect(card.getByRole("alert")).toHaveText("That retry didn't work.");

  await retry.click();
  await expect(card.getByRole("alert")).toContainText(
    "The connection was lost before we heard back.",
  );
  expect(tries).toBe(2);

  await retry.click();
  await expect(card).toContainText("Sent.");
  await expect(card.getByRole("alert")).toHaveCount(0);
  await expect(retry).toHaveCount(0);
  expect(tries).toBe(3);
});

test("Stop ends a streaming turn, and the status line shows its progress", async ({
  page,
}) => {
  await authenticate(page);
  // A real open stream: one progress event, then nothing until it's stopped.
  // (A request held in a route handler doesn't see the page abort it.)
  let closed = false;
  let streams = 0;
  const server = createServer((request, response) => {
    streams += 1;
    response.writeHead(200, {
      "content-type": "text/event-stream",
      "cache-control": "no-cache",
    });
    response.write(
      `event: progress\ndata: ${JSON.stringify({ phase: "planning", elapsed_ms: 400 })}\n\n`,
    );
    request.on("close", () => {
      closed = true;
    });
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address() as AddressInfo;

  try {
    await page.route("**/api/backend/**", async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname.replace("/api/backend", "");
      if (path === "/conversations") {
        await fulfillJson(route, conversationPage([conversation]));
        return;
      }
      if (path === `/conversations/${conversation.id}`) {
        await fulfillJson(route, conversation);
        return;
      }
      if (path === `/conversations/${conversation.id}/messages`) {
        await fulfillJson(route, messagePage([]));
        return;
      }
      if (path === "/chat/stream" && request.method() === "POST") {
        await route.continue({ url: `http://127.0.0.1:${port}/stream` });
        return;
      }
      await route.fulfill({ status: 404, body: "Unhandled mock route" });
    });

    await page.goto(`/app/c/${conversation.id}`);
    await page.getByLabel("Legal question").fill("Explain Article 21");
    await page.getByRole("button", { name: "Send" }).click();

    const status = page.locator("[data-stream-status]");
    await expect(status).toContainText("Planning the research…");
    const stop = page.getByRole("button", { name: "Stop" });
    await expect(stop).toBeVisible();
    await expect(page.getByRole("button", { name: "Send" })).toHaveCount(0);

    await stop.click();
    await expect(
      page.getByText(
        "Generation stopped. Your message and attachments are ready to resend.",
      ),
    ).toBeVisible();
    await expect(status).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Send" })).toBeVisible();
    await expect(page.getByLabel("Legal question")).toHaveValue(
      "Explain Article 21",
    );
    await expect.poll(() => closed).toBe(true);
    // Stopping never sends the question again.
    await page.waitForTimeout(500);
    expect(streams).toBe(1);
  } finally {
    server.closeAllConnections();
    await new Promise((resolve) => server.close(resolve));
  }
});

test("general-information answers show a badge, not the old sentence", async ({
  page,
  context,
}) => {
  await authenticate(page);
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const legacy =
    "Not found in the indexed library; this is general information, not a cited source.";
  const storedBody = "A writ of mandamus compels a public authority to act.";
  const streamedBody = "Article 21 protects life and personal liberty.";
  const row = (
    id: string,
    role: "user" | "assistant",
    content: string,
    extra: Partial<MessageResponse> = {},
  ) =>
    ({
      id,
      conversation_id: conversation.id,
      parent_message_id: null,
      role,
      status: "complete",
      content,
      metadata: {},
      citations: [],
      sources: [],
      created_at: "2026-09-15T10:00:00Z",
      ...extra,
    }) satisfies MessageResponse;
  // A message stored before answer_basis replaced the sentence.
  let history = [
    row("u_old", "user", "What is mandamus?"),
    row("a_old", "assistant", `${legacy}\n\n${storedBody}`, {
      metadata: { answer_basis: "general_knowledge" },
      created_at: "2026-09-15T10:00:01Z",
    }),
  ];

  await page.route("**/api/backend/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace("/api/backend", "");
    if (path === "/conversations") {
      await fulfillJson(route, conversationPage([conversation]));
      return;
    }
    if (path === `/conversations/${conversation.id}`) {
      await fulfillJson(route, conversation);
      return;
    }
    if (path === `/conversations/${conversation.id}/messages`) {
      await fulfillJson(route, messagePage(history));
      return;
    }
    if (path === "/chat/stream" && request.method() === "POST") {
      history = [
        ...history,
        row("u_new", "user", "Explain Article 21", {
          created_at: "2026-09-15T10:01:00Z",
        }),
        row("a_new", "assistant", streamedBody, {
          parent_message_id: "u_new",
          metadata: { agents: ["legal"], answer_basis: "general_knowledge" },
          answer_basis: "general_knowledge",
          created_at: "2026-09-15T10:01:01Z",
        }),
      ];
      const completion = {
        content: streamedBody,
        is_final: true,
        metadata: {
          status: "complete",
          citations: [],
          sources: [],
          usage: { prompt_tokens: 20, completion_tokens: 30, total_tokens: 50 },
          response_metadata: {
            agents: ["legal"],
            answer_basis: "general_knowledge",
            answered: true,
          },
          approval: null,
          conversation_id: conversation.id,
          user_message_id: "u_new",
          assistant_message_id: "a_new",
          user_event_id: "u_new",
          assistant_event_id: "a_new",
          usage_warning: null,
        },
      } satisfies ChatStreamComplete;
      await route.fulfill({
        status: 200,
        contentType: "text/event-stream",
        body: `event: complete\ndata: ${JSON.stringify(completion)}\n\n`,
      });
      return;
    }
    await route.fulfill({ status: 404, body: "Unhandled mock route" });
  });

  await page.goto(`/app/c/${conversation.id}`);
  const answers = page.getByRole("article", { name: "Juris AI response" });
  await expect(answers.first().getByText(storedBody)).toBeVisible({
    timeout: 30_000,
  });
  await expect(page.getByText(legacy)).toHaveCount(0);
  await expect(answers.first().getByText("General information")).toBeVisible();

  await page.getByLabel("Legal question").fill("Explain Article 21");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(answers).toHaveCount(2);
  const streamed = answers.nth(1);
  await expect(streamed.getByText(streamedBody)).toBeVisible();
  await expect(streamed.getByText("General information")).toBeVisible();

  // The tip is reachable by keyboard and explains the badge.
  const tip = streamed.getByRole("button", {
    name: "About general information",
  });
  await tip.focus();
  await expect(tip).toBeFocused();
  await expect(page.getByRole("tooltip")).toContainText(
    "No matching passage was found in the library.",
  );

  // Copying takes the answer only: no badge text, no old sentence.
  await answers.first().hover();
  await answers.first().getByRole("button", { name: "Copy message" }).click();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(
    storedBody,
  );
});

for (const { name, outcome, status, title, message } of [
  {
    name: "an answer cut short by the time limit",
    outcome: { termination_reason: "partial_timeout", answered: false },
    status: "complete",
    title: "Incomplete answer",
    message:
      "This question ran out of time before the answer was finished, so it isn't a full answer. Try again, or ask a narrower question.",
  },
  {
    name: "an answer that stopped early",
    outcome: { completeness: "incomplete", answered: true },
    status: "incomplete",
    title: "This answer is incomplete",
    message:
      "It stopped before it was finished. Try again, or ask a narrower question.",
  },
  {
    name: "an answer that may miss list items",
    outcome: { completeness: "list_may_be_short", answered: true },
    status: "complete",
    title: "This answer may not list every item",
    message: "Check its sources for the full list.",
  },
] as const) {
  test(`${name} says so, streamed and stored`, async ({ page }) => {
    await authenticate(page);
    const partial = "Under Article 21, the right to life";
    const row = (
      id: string,
      role: "user" | "assistant",
      content: string,
      extra: Partial<MessageResponse> = {},
    ) =>
      ({
        id,
        conversation_id: conversation.id,
        parent_message_id: null,
        role,
        status: "complete",
        content,
        metadata: {},
        citations: [],
        sources: [],
        created_at: "2026-09-15T10:00:00Z",
        ...extra,
      }) satisfies MessageResponse;
    let history: MessageResponse[] = [];

    await page.route("**/api/backend/**", async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname.replace("/api/backend", "");
      if (path === "/conversations") {
        await fulfillJson(route, conversationPage([conversation]));
        return;
      }
      if (path === `/conversations/${conversation.id}`) {
        await fulfillJson(route, conversation);
        return;
      }
      if (path === `/conversations/${conversation.id}/messages`) {
        await fulfillJson(route, messagePage(history));
        return;
      }
      if (path === "/chat/stream" && request.method() === "POST") {
        const metadata = {
          agents: ["legal"],
          ...outcome,
        };
        history = [
          row("u_new", "user", "Explain Article 21"),
          row("a_new", "assistant", partial, {
            parent_message_id: "u_new",
            status,
            metadata,
            created_at: "2026-09-15T10:00:01Z",
          }),
        ];
        const completion = {
          content: partial,
          is_final: true,
          metadata: {
            status: "complete",
            citations: [],
            sources: [],
            usage: {
              prompt_tokens: 20,
              completion_tokens: 8,
              total_tokens: 28,
            },
            response_metadata: metadata,
            approval: null,
            conversation_id: conversation.id,
            user_message_id: "u_new",
            assistant_message_id: "a_new",
            user_event_id: "u_new",
            assistant_event_id: "a_new",
            usage_warning: null,
          },
        } satisfies ChatStreamComplete;
        await route.fulfill({
          status: 200,
          contentType: "text/event-stream",
          body: `event: complete\ndata: ${JSON.stringify(completion)}\n\n`,
        });
        return;
      }
      await route.fulfill({ status: 404, body: "Unhandled mock route" });
    });

    await page.goto(`/app/c/${conversation.id}`);
    await page.getByLabel("Legal question").fill("Explain Article 21");
    await page.getByRole("button", { name: "Send" }).click();

    const answer = page.getByRole("article", { name: "Juris AI response" });
    await expect(answer.getByText(partial)).toBeVisible({ timeout: 30_000 });
    const notice = answer.getByRole("status").filter({
      hasText: title,
    });
    await expect(notice).toContainText(message);

    // The stored message says the same after a reload.
    await page.reload();
    await expect(
      page
        .getByRole("article", { name: "Juris AI response" })
        .getByRole("status")
        .filter({ hasText: title }),
    ).toContainText(message);
  });
}

test("a minute rate limit offers a retry; a used-up allowance locks the composer", async ({
  page,
}) => {
  await authenticate(page);
  let chatCalls = 0;
  const resetsAt = new Date(Date.now() + 3 * 3_600_000).toISOString();

  await page.route("**/api/backend/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace("/api/backend", "");

    if (path === "/conversations") {
      await fulfillJson(route, conversationPage([conversation]));
      return;
    }
    if (path === `/conversations/${conversation.id}`) {
      await fulfillJson(route, conversation);
      return;
    }
    if (path === `/conversations/${conversation.id}/messages`) {
      await fulfillJson(route, messagePage([]));
      return;
    }
    if (path === "/me/usage") {
      // Lags behind the 429, as the server's counters can.
      await fulfillJson(route, unlimitedUsage);
      return;
    }
    if (path === "/chat/stream" && request.method() === "POST") {
      chatCalls += 1;
      const error =
        chatCalls === 1
          ? { code: "RATE_LIMIT_EXCEEDED", message: "Too many requests." }
          : {
              code: "USAGE_LIMIT_REACHED",
              message: "Server copy that must not be shown.",
              details: {
                quota_window: "daily",
                limit: 1000,
                used: 1000,
                resets_at: resetsAt,
              },
            };
      await route.fulfill({
        status: 429,
        contentType: "application/json",
        body: JSON.stringify({
          success: false,
          error,
          metadata: { request_id: `req-quota-${chatCalls}` },
        }),
      });
      return;
    }

    await route.fulfill({ status: 404, body: "Unhandled mock route" });
  });

  await page.goto(`/app/c/${conversation.id}`);
  await page.getByLabel("Legal question").fill("Explain Article 21");
  await page.getByRole("button", { name: "Send" }).click();

  await expect(
    page.getByText("Too many requests this minute. Wait and try again."),
  ).toBeVisible();

  await page.getByRole("button", { name: "Send" }).click();
  const notice = page.getByTestId("usage-notice");
  await expect(notice.getByText("Daily usage limit reached")).toBeVisible();
  await expect(notice.getByText(/You can send again/u)).toBeVisible();
  await expect(page.getByRole("button", { name: "Send" })).toBeDisabled();
  await expect(
    page.getByText("Server copy that must not be shown."),
  ).toHaveCount(0);
  // The draft stays, and no second banner repeats the limit.
  await expect(page.getByLabel("Legal question")).toHaveValue(
    "Explain Article 21",
  );
  await expect(page.getByRole("button", { name: "Retry" })).toHaveCount(0);
});

test("chat errors show copy for the code, never the server's message", async ({
  page,
}) => {
  const serverMessage =
    "Cannot reach Ollama at http://ollama:11434. Start the Ollama service, or set GROQ_API_KEY in .env.";
  const leak = /ollama|11434|GROQ_API_KEY|\.env\b/iu;
  const consoleErrors: string[] = [];
  page.on("console", (entry) => {
    if (entry.type() === "error") consoleErrors.push(entry.text());
  });
  await authenticate(page);
  let chatCalls = 0;

  await page.route("**/api/backend/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace("/api/backend", "");

    if (path === "/conversations") {
      await fulfillJson(route, conversationPage([conversation]));
      return;
    }
    if (path === `/conversations/${conversation.id}`) {
      await fulfillJson(route, conversation);
      return;
    }
    if (path === `/conversations/${conversation.id}/messages`) {
      await fulfillJson(route, messagePage([]));
      return;
    }
    if (path === "/chat/stream" && request.method() === "POST") {
      chatCalls += 1;
      const error = {
        success: false,
        error: { code: "CLIENT_CONNECTION_ERROR", message: serverMessage },
        metadata: { request_id: `req-conn-${chatCalls}` },
      };
      // First an HTTP error, then an error event inside the stream.
      await route.fulfill(
        chatCalls === 1
          ? {
              status: 503,
              contentType: "application/json",
              body: JSON.stringify(error),
            }
          : {
              status: 200,
              contentType: "text/event-stream",
              body: `event: error\ndata: ${JSON.stringify(error)}\n\n`,
            },
      );
      return;
    }

    await route.fulfill({ status: 404, body: "Unhandled mock route" });
  });

  const pageText = () =>
    page.evaluate(() =>
      [
        document.body.innerText,
        ...[...document.querySelectorAll("*")].flatMap((element) =>
          [...element.attributes]
            .filter((attribute) => attribute.name !== "xmlns")
            .map((attribute) => attribute.value),
        ),
      ].join("\n"),
    );

  await page.goto(`/app/c/${conversation.id}`);
  for (const requestId of ["req-conn-1", "req-conn-2"]) {
    await page.getByLabel("Legal question").fill("Explain Article 21");
    await page.getByRole("button", { name: "Send" }).click();
    await expect(page.getByText(`Request ID: ${requestId}`)).toBeVisible();
    await expect(
      page.getByText(
        "The legal research service is unavailable right now. Please try again shortly.",
      ),
    ).toBeVisible();
    expect(await pageText()).not.toMatch(leak);
  }
  expect(
    consoleErrors.some((text) => text.includes("[chat] request failed")),
  ).toBe(true);
});

test("shows permission denied for another user's conversation", async ({
  page,
}) => {
  await authenticate(page);
  await page.route("**/api/backend/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace("/api/backend", "");
    if (path === "/conversations" && request.method() === "GET") {
      await fulfillJson(route, conversationPage([]));
      return;
    }
    await route.fulfill({
      status: 403,
      contentType: "application/json",
      body: JSON.stringify({
        success: false,
        error: {
          code: "FORBIDDEN",
          message: "Not permitted to access this conversation.",
        },
        metadata: {},
      }),
    });
  });

  await page.goto(`/app/c/${conversation.id}`);
  await expect(
    page.getByRole("heading", { name: "Could not load conversation" }),
  ).toBeVisible();
});

test("memory settings load from the API", async ({ page }) => {
  await authenticate(page);
  await page.route("**/api/backend/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace("/api/backend", "");
    if (path === "/conversations") {
      await fulfillJson(route, conversationPage([]));
      return;
    }
    if (path === "/memory/settings") {
      await fulfillJson(route, {
        enabled: true,
        consent_updated_at: "2026-09-15T10:00:00Z",
      });
      return;
    }
    if (path === "/memory/items") {
      await fulfillJson(route, {
        items: [
          {
            id: "mem_1",
            kind: "preference",
            content: "Prefers Indian Constitution citations",
            status: "active",
            confidence: 0.9,
            last_used_at: "2026-09-15T10:00:00Z",
            created_at: "2026-09-15T09:00:00Z",
          },
        ],
        pagination: { offset: 0, limit: 20, total: 1, has_more: false },
      });
      return;
    }
    await route.fulfill({ status: 404, body: "Unhandled mock route" });
  });

  await page.goto("/settings/memory");
  await expect(
    page.getByText("Prefers Indian Constitution citations"),
  ).toBeVisible();
});
