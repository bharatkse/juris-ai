import type { Page, Route } from "@playwright/test";

import { expect, test } from "../support/api-guard";

const user = {
  id: "user_admin",
  email: "admin@example.com",
  first_name: "Ada",
  last_name: "Admin",
  gender: null,
  phone_number: null,
  date_of_birth: null,
  created_at: "2026-12-01T10:00:00Z",
  updated_at: "2026-12-01T10:00:00Z",
};

type Setting = {
  key: string;
  value: boolean | number | string | null;
  default_value: boolean | number | string | null;
  value_type: string;
  description: string;
  source: "db" | "env" | "default";
  requires_restart: boolean;
  locked: boolean;
  version: number;
  is_secret: boolean;
  choices: string[];
  minimum?: number | null;
  maximum?: number | null;
};

function setting(overrides: Partial<Setting> & Pick<Setting, "key" | "value">): Setting {
  return {
    default_value: overrides.value,
    value_type: typeof overrides.value === "boolean" ? "bool" : "float",
    description: `${overrides.key} description`,
    source: "default",
    requires_restart: false,
    locked: false,
    version: 0,
    is_secret: false,
    choices: [],
    ...overrides,
  };
}

function initialSettings(): Setting[] {
  return [
    setting({ key: "rag.enabled", value: true }),
    setting({ key: "rag.preload", value: true, requires_restart: true }),
    setting({
      key: "routing.provider",
      value: "default",
      value_type: "enum",
      choices: ["default", "local"],
    }),
    setting({ key: "routing.local_fallback_to_remote", value: false }),
    setting({
      key: "llm.local.base_url",
      value: "http://ollama:11434",
      value_type: "url",
      source: "env",
    }),
    setting({ key: "llm.local.model", value: "qwen3:8b", value_type: "string", locked: true }),
    setting({ key: "planner.timeout_s", value: 45, source: "env", minimum: 1, maximum: 300 }),
  ];
}

function envelope(data: unknown) {
  return JSON.stringify({ success: true, data, metadata: {} });
}

async function fulfillJson(route: Route, data: unknown, status = 200) {
  await route.fulfill({ status, contentType: "application/json", body: envelope(data) });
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

/** A tiny in-memory stand-in for the admin settings API. */
async function mockBackend(page: Page, { admin = true } = {}) {
  const settings = initialSettings();
  const state = { rag: "enabled" as string };

  // The settings shell loads the conversation list (search palette); without
  // this mock the request reached the live backend and its 401 redirected to
  // /login.
  await page.route("**/api/backend/conversations?*", (route) =>
    fulfillJson(route, {
      items: [],
      pagination: { offset: 0, limit: 20, total: 0, has_more: false },
    }),
  );

  await page.route("**/api/backend/capabilities", (route) =>
    fulfillJson(route, {
      rag: state.rag,
      routing_provider: settings.find((s) => s.key === "routing.provider")?.value,
      answer_provider: "groq",
      memory: state.rag === "enabled",
      can_manage_settings: admin,
      llm_user_overrides: false,
      conversation_purge_days: 30,
    }),
  );

  await page.route("**/api/backend/admin/settings**", async (route) => {
    const request = route.request();
    if (!admin) {
      await route.fulfill({
        status: 403,
        contentType: "application/json",
        body: JSON.stringify({
          success: false,
          error: { code: "FORBIDDEN", message: "Only administrators can manage system settings." },
        }),
      });
      return;
    }
    const url = new URL(request.url());
    const key = decodeURIComponent(url.pathname.split("/").pop() ?? "");
    const current = settings.find((s) => s.key === key);

    if (request.method() === "GET") {
      await fulfillJson(route, settings);
      return;
    }
    if (request.method() === "PATCH" && current) {
      const body = request.postDataJSON() as { value: Setting["value"]; version: number };
      if (body.version !== current.version) {
        await route.fulfill({
          status: 409,
          contentType: "application/json",
          body: JSON.stringify({
            success: false,
            error: {
              code: "SETTINGS_VERSION_CONFLICT",
              message: "Setting changed since it was read.",
            },
          }),
        });
        return;
      }
      Object.assign(current, { value: body.value, source: "db", version: current.version + 1 });
      if (key === "rag.enabled") state.rag = body.value ? "enabled" : "disabled";
      await fulfillJson(route, current);
      return;
    }
    if (request.method() === "DELETE" && current) {
      Object.assign(current, { value: current.default_value, source: "default", version: 0 });
      if (key === "rag.enabled") state.rag = "enabled";
      await fulfillJson(route, current);
      return;
    }
    await route.fallback();
  });

  return { settings, state };
}

test("an admin changes a setting and resets it to its default", async ({ page }) => {
  await authenticate(page);
  await mockBackend(page);

  await page.goto("/settings/system?tab=routing");
  await expect(page.getByRole("heading", { name: "System", level: 1 })).toBeVisible();
  await expect(page.getByRole("tab", { selected: true })).toHaveText(["Routing"]);

  const row = page.locator('[data-setting="planner.timeout_s"]');
  await expect(row.getByText("Environment")).toBeVisible();
  await row.getByLabel("Planner timeout (seconds)").fill("90");
  await row.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Planner timeout (seconds) saved.")).toBeVisible();
  await expect(row.getByText("Database")).toBeVisible();

  await row.getByRole("button", { name: "Reset to default" }).click();
  await expect(page.getByText("Planner timeout (seconds) reset to its default.")).toBeVisible();
  await expect(row.getByText("Default")).toBeVisible();

  // Locked and restart-only settings say so.
  await page.getByRole("tab", { name: "Local model" }).click();
  await expect(page.locator('[data-setting="llm.local.model"]').getByText("Locked")).toBeVisible();
  await page.getByRole("tab", { name: "Retrieval" }).click();
  await expect(
    page.locator('[data-setting="rag.preload"]').getByText("Restart required"),
  ).toBeVisible();
});

test("a non-admin neither sees the page in the menu nor gets the settings", async ({ page }) => {
  await authenticate(page);
  let settingsRequested = false;
  await mockBackend(page, { admin: false });
  page.on("request", (request) => {
    if (request.url().includes("/api/backend/admin/settings")) settingsRequested = true;
  });

  await page.goto("/settings/general");
  await expect(page.getByRole("navigation", { name: "Settings" })).toBeVisible();
  await expect(page.getByRole("link", { name: "System" })).toHaveCount(0);

  await page.goto("/settings/system");
  await expect(page.getByText("Only administrators can manage system settings.")).toBeVisible();
  expect(settingsRequested).toBe(false);
});

test("a stale write shows the conflict instead of saving", async ({ page }) => {
  await authenticate(page);
  const backend = await mockBackend(page);

  await page.goto("/settings/system?tab=routing");
  const row = page.locator('[data-setting="planner.timeout_s"]');
  await expect(row.getByText("Environment")).toBeVisible();

  // Someone else saves first: the version this page holds is now stale.
  const timeout = backend.settings.find((s) => s.key === "planner.timeout_s")!;
  timeout.version = 3;

  await row.getByLabel("Planner timeout (seconds)").fill("120");
  await row.getByRole("button", { name: "Save" }).click();

  await expect(row.getByRole("alert")).toHaveText(
    "Someone changed this setting since you loaded it. Reload to see the current value.",
  );
});

test("turning RAG off asks first, and capabilities show it after a refresh", async ({ page }) => {
  await authenticate(page);
  await mockBackend(page);

  await page.goto("/settings/system");
  const row = page.locator('[data-setting="rag.enabled"]');
  await expect(row.getByText("Status: enabled")).toBeVisible();

  await row.getByRole("switch", { name: "Document search" }).click();
  await expect(page.getByText("Turn off document search?")).toBeVisible();
  await page.getByRole("button", { name: "Change" }).click();
  await expect(page.getByText("Document search saved.")).toBeVisible();

  await page.reload();
  await expect(
    page.locator('[data-setting="rag.enabled"]').getByText("Status: disabled"),
  ).toBeVisible();
});
