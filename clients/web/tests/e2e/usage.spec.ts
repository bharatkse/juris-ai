import type { Page, Route } from "@playwright/test";

import { expect, test } from "../support/api-guard";

const user = {
  id: "user_usage",
  email: "member@example.com",
  first_name: "Mira",
  last_name: "Member",
  gender: null,
  phone_number: null,
  date_of_birth: null,
  created_at: "2026-12-01T10:00:00Z",
  updated_at: "2026-12-01T10:00:00Z",
};

const LATER = new Date(Date.now() + 6 * 3_600_000).toISOString();
const NEXT_WEEK = new Date(Date.now() + 5 * 86_400_000).toISOString();

function myUsage(dailyUsed: number, dailyLimit: number | null) {
  return {
    daily: {
      used: dailyUsed,
      ...(dailyLimit === null ? {} : { limit: dailyLimit }),
      resets_at: LATER,
    },
    weekly: { used: 12_000, resets_at: NEXT_WEEK },
    today_queries: [
      {
        request_id: "req-1",
        conversation_id: "conv_1",
        total_tokens: 2_400,
        quota_tokens: 1_800,
        by_model: { "groq/llama": 1_800, "local/qwen3:8b": 600 },
        created_at: new Date().toISOString(),
      },
    ],
    today_query_count: 1,
  };
}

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

async function fulfillError(
  route: Route,
  status: number,
  code: string,
  message: string,
) {
  await route.fulfill({
    status,
    contentType: "application/json",
    body: JSON.stringify({ success: false, error: { code, message } }),
  });
}

async function mockBackend(
  page: Page,
  {
    admin = false,
    dailyUsed = 2_000,
    dailyLimit = 10_000 as number | null,
  } = {},
) {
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
  await page.route("**/api/backend/conversations?*", (route) =>
    fulfillJson(route, {
      items: [],
      pagination: { offset: 0, limit: 20, total: 0, has_more: false },
    }),
  );
  await page.route("**/api/backend/capabilities", (route) =>
    fulfillJson(route, {
      rag: "enabled",
      routing_provider: "default",
      answer_provider: "groq",
      memory: true,
      can_manage_settings: admin,
      llm_user_overrides: false,
      conversation_purge_days: 30,
    }),
  );
  // What `/me/usage` answers; a test raises `dailyLimit` as an admin would.
  const mine = { dailyUsed, dailyLimit, fetches: 0 };
  await page.route("**/api/backend/me/usage", (route) => {
    mine.fetches += 1;
    return fulfillJson(route, myUsage(mine.dailyUsed, mine.dailyLimit));
  });

  const quota = {
    limits: [
      { role: "member", daily_tokens: 10_000, weekly_tokens: 50_000 },
      { role: "admin" },
    ],
    limits_version: 2,
    user_overrides: [] as Array<{
      user_id: string;
      quota_window: string;
      limit?: number | null;
    }>,
    user_overrides_version: 0,
    locked: false,
  };
  const puts: unknown[] = [];
  await page.route("**/api/backend/admin/settings/quota", async (route) => {
    const request = route.request();
    if (request.method() === "GET") {
      await fulfillJson(route, quota);
      return;
    }
    const body = request.postDataJSON() as {
      limits: typeof quota.limits;
      limits_version: number;
      user_overrides: typeof quota.user_overrides;
      user_overrides_version: number;
    };
    puts.push(body);
    if (body.limits_version !== quota.limits_version) {
      await fulfillError(
        route,
        409,
        "SETTINGS_VERSION_CONFLICT",
        "Changed since read.",
      );
      return;
    }
    Object.assign(quota, {
      limits: body.limits,
      limits_version: quota.limits_version + 1,
      user_overrides: body.user_overrides,
      user_overrides_version: quota.user_overrides_version + 1,
    });
    await fulfillJson(route, quota);
  });
  const resets: string[] = [];
  await page.route(
    "**/api/backend/admin/usage/users/*/reset?*",
    async (route) => {
      const url = new URL(route.request().url());
      const window = url.searchParams.get("quota_window") ?? "";
      resets.push(`${route.request().method()} ${url.pathname} ${window}`);
      const cleared = mine.dailyUsed;
      mine.dailyUsed = 0;
      await fulfillJson(route, {
        user_id: user.id,
        windows: [
          {
            quota_window: window,
            window_start: "2026-12-15",
            tokens_cleared: cleared,
          },
        ],
      });
    },
  );
  await page.route("**/api/backend/admin/usage/users?*", (route) => {
    const url = new URL(route.request().url());
    return fulfillJson(route, {
      items: [
        {
          user_id: user.id,
          email: user.email,
          role: "member",
          quota_window: url.searchParams.get("quota_window"),
          window_start: "2026-12-15",
          tokens_used: mine.dailyUsed,
          limit: 10_000,
        },
      ],
      pagination: { offset: 0, limit: 20, total: 1, has_more: false },
    });
  });
  return { quota, puts, mine, resets };
}

test("a member sees their meters and today's questions, and no admin tools", async ({
  page,
}) => {
  await mockBackend(page);
  await page.goto("/settings/usage");

  await expect(
    page.getByRole("heading", { name: "Usage", level: 1 }),
  ).toBeVisible();
  await expect(page.getByText("2,000 of 10,000 tokens")).toBeVisible();
  await expect(
    page.getByRole("progressbar", { name: "Today" }),
  ).toHaveAttribute("aria-valuenow", "20");
  await expect(page.getByText("12,000 tokens · Unlimited")).toBeVisible();

  await page.getByRole("tab", { name: "Today" }).click();
  await expect(page).toHaveURL(/\?tab=today$/u);
  await expect(page.getByRole("cell", { name: "1,800" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Open" })).toHaveAttribute(
    "href",
    "/app/c/conv_1",
  );
  await expect(page.getByRole("tab")).toHaveText(["Overview", "Today"]);
});

test("an unlimited user still sees what they used and when it resets", async ({
  page,
}) => {
  await mockBackend(page, { dailyUsed: 3_400, dailyLimit: null });
  await page.goto("/settings/usage");

  await expect(page.getByText("3,400 tokens · Unlimited")).toBeVisible();
  await expect(page.getByText("12,000 tokens · Unlimited")).toBeVisible();
  await expect(page.getByRole("progressbar")).toHaveCount(0);
  await expect(page.getByText(/^Resets /u)).toHaveCount(2);
});

test("a locked user's usage is reset from the table, and their meter is 0 again", async ({
  page,
}) => {
  const { resets } = await mockBackend(page, {
    admin: true,
    dailyUsed: 10_000,
  });
  await page.goto("/settings/usage");
  await expect(page.getByText("10,000 of 10,000 tokens")).toBeVisible();

  await page.getByRole("tab", { name: "By user" }).click();
  await page
    .getByRole("button", { name: "Reset usage for member@example.com" })
    .click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("Their usage history is kept.");
  await dialog.getByRole("button", { name: "Reset usage" }).click();

  await expect(
    page.getByText("Usage for today reset for member@example.com."),
  ).toBeVisible();
  expect(resets).toEqual([
    "POST /api/backend/admin/usage/users/user_usage/reset daily",
  ]);
  // Every usage query refetches: the meter, and the composer's lock with it.
  await expect(
    page.getByRole("cell", { name: "0 (0%)", exact: true }),
  ).toBeVisible();
  await page.getByRole("tab", { name: "Overview" }).click();
  await expect(page.getByText("0 of 10,000 tokens")).toBeVisible();
});

test("a past window has no reset", async ({ page }) => {
  await mockBackend(page, { admin: true });
  await page.goto("/settings/usage?tab=users");
  await expect(
    page.getByRole("button", { name: "Reset usage for member@example.com" }),
  ).toBeVisible();

  await page.getByLabel("Including the date").fill("2026-12-01");
  await expect(page.getByRole("button", { name: /^Reset usage/u })).toHaveCount(
    0,
  );
});

test("an admin changes the limits, adds a user limit, and sees usage by user", async ({
  page,
}) => {
  const { puts } = await mockBackend(page, { admin: true });
  await page.goto("/settings/usage?tab=users");

  await expect(
    page.getByRole("heading", { name: "Usage by user" }),
  ).toBeVisible();
  await expect(
    page.getByRole("cell", { name: /^member@example.com/u }),
  ).toBeVisible();

  await page.getByRole("tab", { name: "Limits" }).click();
  await expect(page).toHaveURL(/\?tab=limits$/u);
  await page.getByLabel("member daily limit").fill("20000");
  await page.getByText("For one user (0)").click();
  await page.getByRole("button", { name: "Add user limit" }).click();
  await page.getByLabel("User ID").fill("user_heavy");
  await page
    .getByLabel("Window", { exact: true })
    .last()
    .selectOption("weekly");
  await page.getByLabel("User limit", { exact: true }).fill("abc");
  await page.getByRole("button", { name: "Save limits" }).click();
  await expect(page.getByText(/enter a whole number/u)).toBeVisible();
  expect(puts).toHaveLength(0);

  // Empty: no limit for this user's week.
  await page.getByLabel("User limit", { exact: true }).fill("");
  await page.getByRole("button", { name: "Save limits" }).click();
  await expect(page.getByText("Usage limits saved.")).toBeVisible();
  expect(puts[0]).toEqual({
    limits: [
      { role: "member", daily_tokens: 20_000, weekly_tokens: 50_000 },
      { role: "admin", daily_tokens: null, weekly_tokens: null },
    ],
    limits_version: 2,
    user_overrides: [
      { user_id: "user_heavy", quota_window: "weekly", limit: null },
    ],
    user_overrides_version: 0,
  });
});

test("a stale save of the limits shows the conflict", async ({ page }) => {
  const { quota } = await mockBackend(page, { admin: true });
  await page.goto("/settings/usage?tab=limits");
  await expect(page.getByLabel("member daily limit")).toHaveValue("10000");
  quota.limits_version = 9; // Someone else saved meanwhile.

  await page.getByLabel("member weekly limit").fill("60000");
  await page.getByRole("button", { name: "Save limits" }).click();
  await expect(page.getByText(/Someone changed these limits/u)).toBeVisible();
});

test("the composer warns from 80% of an allowance and links to usage", async ({
  page,
}) => {
  await mockBackend(page, { dailyUsed: 8_500 });
  await page.goto("/app");

  const notice = page.getByTestId("usage-notice");
  await expect(notice).toContainText(
    "You've used 85% of your daily allowance.",
  );
  await expect(page.getByRole("button", { name: "Send" })).toBeDisabled(); // empty draft
  await page.getByLabel("Legal question").fill("Explain Article 21");
  await expect(page.getByRole("button", { name: "Send" })).toBeEnabled();
  await notice.getByRole("link", { name: "View usage" }).click();
  await expect(page).toHaveURL(/\/settings\/usage$/u);
});

test("a locked composer unlocks on focus once an admin raises the limit", async ({
  page,
}) => {
  const { mine } = await mockBackend(page, { dailyUsed: 10_000 });
  await page.goto("/app");

  const notice = page.getByTestId("usage-notice");
  await expect(notice).toContainText("Daily usage limit reached");
  await page.getByLabel("Legal question").fill("Explain Article 21");
  await expect(page.getByRole("button", { name: "Send" })).toBeDisabled();

  mine.dailyLimit = 20_000; // An admin raised the member limit.
  const before = mine.fetches;
  await page.evaluate(() => {
    window.dispatchEvent(new Event("visibilitychange"));
  });

  await expect.poll(() => mine.fetches).toBeGreaterThan(before);
  await expect(notice).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Send" })).toBeEnabled();
});

test("a locked composer rechecks every minute without focus", async ({
  page,
}) => {
  await page.clock.install();
  const { mine } = await mockBackend(page, { dailyUsed: 10_000 });
  await page.goto("/app");

  await expect(page.getByTestId("usage-notice")).toContainText(
    "Daily usage limit reached",
  );
  mine.dailyLimit = 20_000;
  const before = mine.fetches;
  await page.clock.runFor(61_000);

  await expect.poll(() => mine.fetches).toBeGreaterThan(before);
  await expect(page.getByTestId("usage-notice")).toHaveCount(0);
});
