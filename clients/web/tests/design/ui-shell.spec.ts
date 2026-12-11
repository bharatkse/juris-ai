// Workspace-shell screenshots (sidebar expanded/collapsed, profile menu, mobile
// drawer, dark mode, failed/cancelled turns). BFF responses are intercepted;
// FastAPI is never called. Output: test-results/ui-shell/<UI_SHELL_PHASE>/.
import { mkdirSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { expect, test, type Page, type Route } from "@playwright/test";

const phase = process.env.UI_SHELL_PHASE ?? "after";
const outputDirectory = fileURLToPath(
  new URL(`../../test-results/ui-shell/${phase}`, import.meta.url),
);
const fixedNow = new Date("2026-09-15T12:00:00Z").getTime();

const user = {
  id: "shell-user",
  email: "researcher@example.com",
  first_name: "Asha",
  last_name: "Rao",
  created_at: "2026-09-01T09:00:00Z",
  updated_at: "2026-09-15T10:00:00Z",
};

const base = {
  user_id: user.id,
  is_active: true,
  memory_disabled: false,
  created_at: "2026-09-01T09:00:00Z",
};

const thread = {
  ...base,
  id: "shell-thread",
  title: "Article 21 research",
  updated_at: "2026-09-15T10:00:00Z",
};

const history = [
  thread,
  ["shell-today-2", "Bail eligibility research", "2026-09-15T08:15:00Z"],
  ["shell-yesterday", "Contract review notes", "2026-09-14T18:30:00Z"],
  ["shell-week-1", "Authority under Article 14", "2026-09-12T10:00:00Z"],
  [
    "shell-week-2",
    "Whether a delayed departmental inquiry under Article 311 can proceed after superannuation",
    "2026-09-10T13:10:00Z",
  ],
  ["shell-older-1", "Consumer complaint draft", "2026-08-10T11:00:00Z"],
].map((item) =>
  Array.isArray(item)
    ? { ...base, id: item[0], title: item[1], updated_at: item[2] }
    : item,
);

function message(
  id: string,
  role: "user" | "assistant",
  status: string,
  content: string,
  minute: number,
  extra: Record<string, unknown> = {},
) {
  return {
    id,
    conversation_id: thread.id,
    parent_message_id: null,
    role,
    status,
    content,
    metadata: {},
    citations: [],
    sources: [],
    created_at: `2026-09-15T10:${String(minute).padStart(2, "0")}:00Z`,
    ...extra,
  };
}

const messages = [
  message("m1", "user", "complete", "Explain Article 21.", 0),
  message(
    "m2",
    "assistant",
    "complete",
    "Article 21 protects **life and personal liberty**. Any procedure limiting it must be fair, just and reasonable.",
    1,
    {
      metadata: {
        citations: [
          {
            title: "Constitution of India",
            source: "Article 21",
            reference: "Art. 21",
            page: null,
            snippet: "No person shall be deprived of his life…",
          },
        ],
        sources: [],
      },
    },
  ),
  message("m3", "user", "complete", "And Article 14?", 2),
  message("m4", "assistant", "cancelled", "", 3),
  message("m5", "user", "complete", "Summarise Maneka Gandhi.", 4),
  message("m6", "assistant", "failed", "", 5, {
    error_code: "EXECUTION_TIMEOUT",
  }),
];

function page_(items: unknown[]) {
  return {
    items,
    pagination: { offset: 0, limit: 100, total: items.length, has_more: false },
  };
}

async function fulfill(route: Route, data: unknown) {
  await route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify({ success: true, data, metadata: {} }),
  });
}

async function installMocks(page: Page) {
  await page.addInitScript((timestamp) => {
    Date.now = () => timestamp;
  }, fixedNow);
  await page.route("**/api/auth/me", (route) => fulfill(route, user));
  await page.route("**/api/backend/**", async (route) => {
    const backendPath = new URL(route.request().url()).pathname.replace(
      "/api/backend",
      "",
    );
    if (backendPath === "/conversations") return fulfill(route, page_(history));
    if (backendPath === `/conversations/${thread.id}`)
      return fulfill(route, thread);
    if (backendPath === `/conversations/${thread.id}/messages`)
      return fulfill(route, page_(messages));
    if (backendPath === "/health")
      return fulfill(route, { status: "ok", service: "juris-ai" });
    if (backendPath === "/capabilities")
      return fulfill(route, { rag: "enabled" });
    if (backendPath === "/memory/settings")
      return fulfill(route, { enabled: true });
    return route.fulfill({
      status: 404,
      contentType: "application/json",
      body: JSON.stringify({
        success: false,
        error: { code: "NOT_FOUND", message: "Unhandled shell mock." },
      }),
    });
  });
}

async function shot(page: Page, name: string) {
  mkdirSync(outputDirectory, { recursive: true });
  await page.addStyleTag({
    content:
      "*,*::before,*::after{animation:none!important;transition:none!important;caret-color:transparent!important}nextjs-portal{display:none!important}",
  });
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({
    path: path.join(outputDirectory, `${name}.png`),
    animations: "disabled",
  });
}

async function setup(page: Page, theme: "light" | "dark") {
  await page.context().addCookies([
    {
      name: "juris_access_token",
      value: "design-only-token",
      domain: "127.0.0.1",
      path: "/",
      httpOnly: true,
      sameSite: "Lax",
    },
  ]);
  await page.addInitScript((value) => {
    if (!sessionStorage.getItem("ui-shell-init")) {
      localStorage.clear();
      sessionStorage.setItem("ui-shell-init", "1");
    }
    localStorage.setItem("juris-theme", value);
  }, theme);
  await installMocks(page);
  await page.goto(`/app/c/${thread.id}`);
  await expect(page.getByText("Explain Article 21.")).toBeVisible();
}

test.describe("ui shell", () => {
  test("desktop", async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== "design-1440");
    await setup(page, "light");
    await shot(page, "desktop-light-sidebar-expanded");

    await page
      .getByRole("complementary", { name: "Workspace navigation" })
      .getByRole("button", { name: "Asha Rao" })
      .click();
    await expect(page.getByRole("menu", { name: "Account" })).toBeVisible();
    await shot(page, "desktop-light-profile-menu");
    await page.keyboard.press("Escape");

    await page.getByRole("button", { name: "Collapse sidebar" }).click();
    await shot(page, "desktop-light-sidebar-collapsed");
    await page.getByRole("button", { name: "Expand sidebar" }).first().click();
  });

  test("desktop dark", async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== "design-1440");
    await setup(page, "dark");
    await shot(page, "desktop-dark-sidebar-expanded");
    await page
      .getByRole("complementary", { name: "Workspace navigation" })
      .getByRole("button", { name: "Asha Rao" })
      .click();
    await shot(page, "desktop-dark-profile-menu");
  });

  test("mobile drawer", async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== "design-360");
    for (const theme of ["light", "dark"] as const) {
      await setup(page, theme);
      await shot(page, `mobile-${theme}-thread`);
      await page.getByRole("button", { name: "Open sidebar" }).click();
      await expect(
        page.getByRole("button", { name: "Close sidebar" }),
      ).toBeVisible();
      await shot(page, `mobile-${theme}-drawer`);
    }
  });
});
