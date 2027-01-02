import type { Page, Route } from "@playwright/test";

import type { ApprovalDraft, Integrations } from "../../src/types/api";
import { expect, test } from "../support/api-guard";

const ORIGIN = "http://127.0.0.1:3110";
const CONVERSATION = "conv_gmail";
const APPROVAL = "approval_gmail";

const json = (route: Route, data: unknown) =>
  route.fulfill({
    contentType: "application/json",
    body: JSON.stringify({ success: true, data, metadata: {} }),
  });

const page_ = (items: unknown[]) => ({
  items,
  pagination: { offset: 0, limit: 100, total: items.length, has_more: false },
});

const conversation = {
  id: CONVERSATION,
  user_id: "user_e2e",
  title: "Reminder to the client",
  is_active: true,
  memory_disabled: false,
  created_at: "2027-01-01T10:00:00Z",
  updated_at: "2027-01-01T10:00:00Z",
};

/** The API of a signed-in user; `answer` comes first. */
async function signedIn(
  page: Page,
  answer: (path: string, route: Route) => unknown,
) {
  await page.context().addCookies([
    {
      name: "juris_access_token",
      value: "e2e-access-token",
      url: ORIGIN,
      httpOnly: true,
      sameSite: "Lax",
    },
  ]);
  await page.route("**/api/auth/me", (route) =>
    json(route, { id: "user_e2e", email: "asha@example.org", first_name: "Asha" }),
  );
  await page.route("**/api/backend/**", async (route) => {
    const path = new URL(route.request().url()).pathname.replace(
      "/api/backend",
      "",
    );
    const data = await answer(path, route);
    if (data !== undefined) return json(route, data);
    if (path === "/conversations") return json(route, page_([conversation]));
    if (path === `/conversations/${CONVERSATION}`) return json(route, conversation);
    if (path === "/capabilities") {
      return json(route, {
        rag: "enabled",
        routing_provider: "default",
        answer_provider: "groq",
        memory: true,
        can_manage_settings: false,
        llm_user_overrides: false,
        conversation_purge_days: 30,
      });
    }
    return route.fulfill({ status: 404, body: "" });
  });
}

test("an email goes out after the approval and Google's question, each answered once", async ({
  page,
}) => {
  const base = {
    approval_id: APPROVAL,
    expires_at: "2099-01-01T00:00:00Z",
    from_own_account: true,
  };
  let approval: Record<string, unknown> = { ...base, status: "waiting" };
  const posted: Array<[string, unknown]> = [];
  await signedIn(page, (path, route) => {
    const request = route.request();
    if (path === `/conversations/${CONVERSATION}/messages`) {
      return page_([
        {
          id: "msg_1",
          conversation_id: CONVERSATION,
          parent_message_id: null,
          role: "assistant",
          status: "complete",
          content: "I need your approval before sending this.",
          metadata: { agents: ["legal"], approval },
          citations: [],
          sources: [],
          created_at: "2027-01-01T10:02:00Z",
        },
      ]);
    }
    if (path === `/approvals/${APPROVAL}/draft`) {
      return {
        approval_id: APPROVAL,
        tool_name: "email_send",
        route: { server: "google-gmail", sandbox: false, needs_connection: true },
        fields: {
          to: "client@example.org",
          subject: "Case 84021",
          body: "Please sign.",
        },
        invalid_fields: [],
        fingerprint: "f".repeat(64),
        sender: "asha@example.org",
      } satisfies ApprovalDraft;
    }
    const confirmation = path === `/approvals/${APPROVAL}/confirmation`;
    if (confirmation && request.method() === "GET") {
      return {
        outcome: "needs_confirmation",
        title: "Allow Juris AI to use send_message for this recipient?",
        text: "To: client@example.org\n\nSubject: Case 84021\n\nBody:\nPlease sign.",
      };
    }
    if (request.method() === "POST") {
      posted.push([path, request.postDataJSON()]);
      approval = {
        ...base,
        status: "approved",
        ...(confirmation
          ? { resume_status: "completed", send_outcome: "sent" }
          : { resume_status: "not_resumed", send_outcome: "needs_confirmation" }),
      };
      return approval;
    }
    return undefined;
  });

  await page.goto(`/app/c/${CONVERSATION}`);
  await expect(page.getByText("From: asha@example.org")).toBeVisible();
  await page.getByRole("button", { name: "Approve", exact: true }).click();

  await expect(
    page.getByText("One more step: confirm with Google. Nothing has been sent yet."),
  ).toBeVisible();
  await expect(page.locator('[data-field="google-question"]')).toContainText(
    "Please sign.",
  );
  await expect(page.locator('[data-field="body"]')).toHaveText("Please sign.");
  expect(posted).toHaveLength(1);

  await page.getByRole("button", { name: "Allow once" }).click();

  await expect(page.getByText(/^Accepted by Gmail\./u)).toBeVisible();
  await expect(page.getByRole("button", { name: "Allow once" })).toHaveCount(0);
  expect(posted).toEqual([
    [
      `/approvals/${APPROVAL}`,
      { decision: "approve", draft_fingerprint: "f".repeat(64) },
    ],
    [`/approvals/${APPROVAL}/confirmation`, { allow: true }],
  ]);
});

test("Google's POST from its own site ends signed in, in Settings", async ({
  page,
}) => {
  await signedIn(page, (path) =>
    path === "/connections"
      ? ({
          integrations: [{ integration: "gmail", available: true }],
        } satisfies Integrations)
      : undefined,
  );
  // The real route, without an API behind it: the flow's cookie is missing.
  await page.route("**/api/connections/gmail/callback", (route) =>
    route.continue(),
  );
  await page.route("https://accounts.google.test/", (route) =>
    route.fulfill({
      contentType: "text/html",
      body: `<form method="post" action="${ORIGIN}/api/connections/gmail/callback">
        <input name="state" value="s"><input name="code" value="marked-code">
        <button>Continue</button></form>`,
    }),
  );
  await page.goto("https://accounts.google.test/");
  await page.getByRole("button", { name: "Continue" }).click();

  // Not the login page: the session came along again.
  await expect(page).toHaveURL(`${ORIGIN}/settings/integrations?integration=gmail&result=expired`);
  await expect(page.getByText(/took too long or was opened twice/u)).toBeVisible();
  await expect(page.getByRole("button", { name: "Connect Gmail" })).toBeVisible();
  expect(await page.content()).not.toContain("marked-code");
});
