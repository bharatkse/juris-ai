import type { Page, Route } from "@playwright/test";

import { expect, test } from "../support/api-guard";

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

let conversationCreateCount = 0;

function conversationPage(items: (typeof conversation)[] = [conversation]) {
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

test.beforeEach(async ({ page }) => {
  conversationCreateCount = 0;
  await authenticate(page);
  await page.route("**/api/backend/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace("/api/backend", "");
    if (path === "/conversations" && request.method() === "POST") {
      conversationCreateCount += 1;
      await fulfillJson(route, conversation, 201);
      return;
    }
    if (path === "/conversations") {
      await fulfillJson(route, conversationPage());
      return;
    }
    if (path === `/conversations/${conversation.id}`) {
      await fulfillJson(route, conversation);
      return;
    }
    if (path === `/conversations/${conversation.id}/messages`) {
      await fulfillJson(route, {
        items: [],
        pagination: { offset: 0, limit: 100, total: 0, has_more: false },
      });
      return;
    }
    if (path === "/memory/settings") {
      await fulfillJson(route, {
        enabled: true,
        consent_updated_at: "2026-09-15T10:00:00Z",
      });
      return;
    }
    if (path === "/memory/items" && request.method() === "GET") {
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
    if (path === "/memory/items/mem_1") {
      await fulfillJson(route, {
        id: "mem_1",
        kind: "preference",
        content: "Prefers Indian Constitution citations",
        status: "active",
        confidence: 0.9,
        last_used_at: "2026-09-15T10:00:00Z",
        created_at: "2026-09-15T09:00:00Z",
      });
      return;
    }
    if (path.startsWith("/memory/items") && request.method() === "POST") {
      await fulfillJson(
        route,
        {
          id: "mem_new",
          kind: "fact",
          content: "Remember to cite Article 14",
          status: "active",
          confidence: 1,
          last_used_at: "2026-09-15T10:00:00Z",
          created_at: "2026-09-15T10:00:00Z",
        },
        201,
      );
      return;
    }
    if (path === "/memory/items/mem_1" && request.method() === "DELETE") {
      await route.fulfill({ status: 204, body: "" });
      return;
    }
    if (path === "/health") {
      await fulfillJson(route, { status: "ok", service: "juris-ai" });
      return;
    }
    await route.fulfill({ status: 404, body: "Unhandled mock route" });
  });
});

test("profile menu opens settings and hides admin", async ({ page }) => {
  await page.goto("/app");
  await expect(page.getByRole("link", { name: "Settings" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Memory" })).toHaveCount(0);
  await page.getByRole("button", { name: /legal researcher/iu }).click();
  const menu = page.getByRole("menu", { name: "Account" });
  await expect(menu).toBeVisible();
  await expect(menu.getByRole("menuitem", { name: "Admin" })).toHaveCount(0);
  await menu.getByRole("menuitem", { name: "Settings", exact: true }).click();
  await expect(page).toHaveURL(/\/settings\/general/u);
  await expect(page.getByRole("link", { name: "Back to chat" })).toBeVisible();
});

test("hidden settings pages are off the nav and their URLs are not found", async ({
  page,
}) => {
  await page.goto("/settings/general");
  const nav = page.getByRole("navigation", { name: "Settings" });
  await expect(nav.getByRole("link", { name: "General" })).toBeVisible();
  for (const label of [
    "Notifications",
    "Integrations",
    "Permissions",
    "API keys",
  ]) {
    await expect(nav.getByRole("link", { name: label })).toHaveCount(0);
  }
  await page.goto("/app");
  await page.getByRole("button", { name: /legal researcher/iu }).click();
  const menu = page.getByRole("menu", { name: "Account" });
  await expect(
    menu.getByRole("menuitem", { name: "Settings", exact: true }),
  ).toBeVisible();
  for (const label of ["Integrations", "Permissions"]) {
    await expect(menu.getByRole("menuitem", { name: label })).toHaveCount(0);
  }
  for (const path of [
    "notifications",
    "integrations",
    "permissions",
    "api-keys",
  ]) {
    // next dev streams notFound() with status 200, so check the page itself.
    await page.goto(`/settings/${path}`);
    await expect(
      page.getByRole("heading", { name: "Page not found" }),
    ).toBeVisible();
    await expect(
      page.getByRole("navigation", { name: "Settings" }),
    ).toHaveCount(0);
  }
});

test("memory master-detail", async ({ page }) => {
  await page.goto("/settings/memory");
  await expect(
    page.getByRole("heading", { name: "Memory", exact: true }),
  ).toBeVisible();
  await page
    .getByRole("link", { name: /Prefers Indian Constitution/u })
    .click();
  await expect(page).toHaveURL(/\/settings\/memory\/mem_1/u);
  await expect(page.getByRole("button", { name: "Copy" })).toBeVisible();
});

test("matters create flow", async ({ page }) => {
  await page.goto("/matters");
  await expect(page.getByText("No matters yet")).toBeVisible();
  await page
    .getByRole("main")
    .getByRole("button", { name: "New matter" })
    .click();
  const dialog = page.getByRole("dialog", { name: "New matter" });
  await dialog.getByLabel("Matter name").fill("Constitution workspace");
  await dialog.getByLabel("Matter description").fill("Article 21 research");
  await dialog.getByRole("button", { name: "Create", exact: true }).click();
  await expect(page).toHaveURL(/\/matters\//u);
  await expect(
    page.getByRole("heading", { name: "Constitution workspace" }),
  ).toBeVisible();
  await expect(
    page.locator("#main-content").getByText("Article 21 research"),
  ).toBeVisible();

  // The new matter is a card on the index, found by its description.
  await page.goto("/matters");
  const cards = page.getByRole("list", { name: "Matters" }).getByRole("link");
  await expect(cards).toHaveCount(1);
  await expect(cards.first()).toContainText("Constitution workspace");
  await expect(cards.first()).toContainText("0 documents");
  await expect(cards.first()).toContainText(
    /Active (just now|\d+ minutes? ago)/u,
  );
  await page.getByLabel("Search matters").fill("article 21");
  await expect(cards).toHaveCount(1);
  await page.getByLabel("Search matters").fill("tenancy");
  await expect(page.getByText("No matters match that search.")).toBeVisible();
  await page.getByLabel("Search matters").fill("");
  await cards.first().click();
  await expect(
    page.getByRole("heading", { name: "Constitution workspace" }),
  ).toBeVisible();
  await expect(page.getByText("Saved on this device")).toHaveCount(0);
  const info = page.getByRole("button", { name: "Where matters are stored" });
  await info.hover();
  await expect(page.getByRole("tooltip")).toHaveText(
    "Matters are stored in this browser for now and won't sync to other devices.",
  );
  await page.mouse.move(0, 0);
  await expect(page.getByRole("tooltip")).toHaveCount(0);
  await info.focus();
  await expect(page.getByRole("tooltip")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("tooltip")).toHaveCount(0);
});

test("a matter's details panel collapses on desktop and is a drawer on mobile", async ({
  page,
}) => {
  await page.goto("/matters");
  await page
    .getByRole("main")
    .getByRole("button", { name: "New matter" })
    .click();
  await page.getByLabel("Matter name").fill("Bail matter");
  await page.getByRole("button", { name: "Create", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Bail matter" }),
  ).toBeVisible();

  const panel = page.locator("[data-matter-panel]");
  const instructions = panel.getByLabel("Matter instructions");
  await expect(instructions).toBeVisible();
  const chats = page.getByRole("heading", { name: "Chats" });
  // Side by side: the panel starts right of the chats.
  expect((await panel.boundingBox())!.x).toBeGreaterThan(
    (await chats.boundingBox())!.x + 300,
  );
  const toggle = page.getByRole("button", { name: "Hide details" });
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await toggle.click();
  await expect(instructions).toBeHidden();
  await page.getByRole("button", { name: "Show details" }).click();
  await expect(instructions).toBeVisible();

  await page.setViewportSize({ width: 390, height: 800 });
  await expect(instructions).toBeHidden();
  const details = page.getByRole("button", { name: "Details", exact: true });
  await details.click();
  await expect(instructions).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Close matter details" }),
  ).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(instructions).toBeHidden();
  await expect(details).toBeFocused();
});

test("pin from conversation menu", async ({ page }) => {
  await page.goto("/app");
  await expect(page.getByText("Pin items from their … menu")).toBeVisible();
  await page.getByRole("button", { name: /Actions for Article 21/u }).click();
  await page.getByRole("menuitem", { name: "Pin" }).click();
  const pinned = page.getByLabel("Pinned");
  await expect(
    pinned.getByRole("link", { name: "Article 21 research" }),
  ).toBeVisible();
  await expect(
    page
      .getByRole("navigation", { name: "Conversation history" })
      .getByRole("link", { name: "Article 21 research" }),
  ).toHaveCount(0);
});

test("sidebar menu clicks never create a conversation", async ({ page }) => {
  await page.goto("/app");
  await page.getByRole("link", { name: "Library" }).click();
  await expect(page).toHaveURL(/\/library$/u);
  await page.getByRole("button", { name: "Search", exact: true }).click();
  const search = page.getByRole("dialog", { name: "Search" });
  await expect(search).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(search).toBeHidden();
  await page
    .getByRole("complementary")
    .getByRole("link", { name: "Matters", exact: true })
    .click();
  await expect(page).toHaveURL(/\/matters$/u);
  await expect(
    page.getByRole("complementary").getByText("No matters yet"),
  ).toHaveCount(0);
  await expect(page.getByRole("link", { name: "View all" })).toHaveCount(0);
  await expect(
    page
      .getByRole("complementary", { name: "Workspace navigation" })
      .getByRole("button", { name: "New matter" }),
  ).toHaveCount(0);
  await page.getByRole("button", { name: /legal researcher/iu }).click();
  await page.getByRole("menuitem", { name: "Settings", exact: true }).click();
  await expect(page).toHaveURL(/\/settings\/general/u);
  expect(conversationCreateCount).toBe(0);
});

test("library is reachable from expanded, rail, and drawer", async ({
  page,
}) => {
  await page.goto("/app");
  const library = page.getByRole("link", { name: "Library" });
  await library.click();
  await expect(page).toHaveURL(/\/library$/u);
  await expect(page.getByRole("heading", { name: "Library" })).toBeVisible();
  await expect(library).toHaveAttribute("aria-current", "page");
  expect(await library.getAttribute("class")).toContain("bg-sidebar-active");

  await page.getByRole("button", { name: "Collapse sidebar" }).click();
  await page.getByRole("link", { name: "Library" }).click();
  await expect(page).toHaveURL(/\/library$/u);

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/app");
  await page.getByRole("button", { name: "Open sidebar" }).click();
  await page.getByRole("link", { name: "Library" }).click();
  await expect(page).toHaveURL(/\/library$/u);
  await expect(page.getByRole("heading", { name: "Library" })).toBeVisible();
});

test("sidebar logo row lines up with the nav rows", async ({ page }) => {
  await page.goto("/app");
  const logo = page.getByRole("link", { name: "Juris AI workspace" });
  const library = page.getByRole("link", { name: "Library" });
  const slot = (row: typeof logo) =>
    row.locator(".nav-icon-slot").boundingBox();

  const [logoRow, navRow] = [
    await logo.boundingBox(),
    await library.boundingBox(),
  ];
  const [logoSlot, navSlot] = [await slot(logo), await slot(library)];
  expect(logoRow?.height).toBe(navRow?.height);
  expect(logoRow?.x).toBe(navRow?.x);
  expect(logoSlot?.x).toBe(navSlot?.x);
  expect(logoSlot?.width).toBe(navSlot?.width);
  await expect(logo.locator("[data-brand-wordmark]")).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Collapse sidebar" }),
  ).toBeVisible();
});

test("in the rail the mark is the expand control", async ({ page }) => {
  await page.goto("/app");
  const library = page.getByRole("link", { name: "Library" });
  const collapse = page.getByRole("button", { name: "Collapse sidebar" });
  const expand = page.getByRole("button", { name: "Expand sidebar" });
  const center = async (box: Promise<{ x: number; width: number } | null>) => {
    const b = await box;
    return (b?.x ?? 0) + (b?.width ?? 0) / 2;
  };

  for (const open of ["click", "Enter", "Space", "ControlOrMeta+B"] as const) {
    await collapse.click();
    await expect(expand).toHaveCount(1);
    await expect(expand).toHaveAttribute("aria-expanded", "false");
    await expect(expand.locator("svg[data-brand-mark]")).toBeVisible();
    await expect(
      page.getByRole("link", { name: "Juris AI workspace" }),
    ).toBeHidden();
    expect(await center(expand.locator(".nav-icon-slot").boundingBox())).toBe(
      await center(library.locator(".nav-icon-slot").boundingBox()),
    );

    if (open === "click") {
      await expand.hover();
      await expect(page.getByRole("tooltip")).toHaveText("Juris AI");
      await expand.click();
    } else if (open === "ControlOrMeta+B") {
      await page.keyboard.press(open);
    } else {
      // Reach it by keyboard so :focus-visible (the ring) applies.
      await page.locator('[data-nav-id="new-chat"]').focus();
      await page.keyboard.press("Shift+Tab");
      await expect(expand).toBeFocused();
      expect(
        await expand.evaluate((el) => getComputedStyle(el).boxShadow),
      ).not.toBe("none");
      await page.keyboard.press(open);
    }
    await expect(expand).toHaveCount(0);
    await expect(collapse).toBeVisible();
    await expect(
      page.getByRole("link", { name: "Juris AI workspace" }),
    ).toBeVisible();
  }
});

test("chats and tasks lists history newest first, under date headings", async ({
  page,
}) => {
  await page.addInitScript(() => {
    Date.now = () => new Date("2026-09-15T12:00:00").getTime();
  });
  await page.route("**/api/backend/conversations**", async (route) => {
    if (route.request().method() === "GET") {
      await fulfillJson(
        route,
        conversationPage([
          {
            ...conversation,
            id: "conv_old",
            title: "August research",
            updated_at: "2026-08-20T11:00:00Z",
          },
          conversation,
          {
            ...conversation,
            id: "conv_yesterday",
            title: "Yesterday thread",
            updated_at: "2026-09-14T11:00:00Z",
          },
        ]),
      );
      return;
    }
    await route.fallback();
  });
  await page.goto("/app");
  await expect(page.getByText("Chats and tasks")).toBeVisible();
  const groups = page
    .getByRole("navigation", { name: "Conversation history" })
    .getByRole("group");
  await expect(groups.getByRole("heading")).toHaveText([
    "Today",
    "Yesterday",
    "Older",
  ]);
  await expect(
    page.getByRole("group", { name: "Yesterday" }).getByRole("link"),
  ).toHaveText(["Yesterday thread"]);
  const history = page.getByRole("navigation", {
    name: "Conversation history",
  });
  const titles = ["Article 21 research", "Yesterday thread", "August research"];
  await expect(history.getByRole("link", { name: titles[0] })).toBeVisible();
  const order = await history
    .getByRole("link")
    .evaluateAll(
      (links, wanted) =>
        links
          .map(
            (link) =>
              link.getAttribute("aria-label") ?? link.textContent?.trim() ?? "",
          )
          .filter((name) => wanted.some((title) => name.includes(title))),
      titles,
    );
  expect(order.map((name) => titles.find((t) => name.includes(t)))).toEqual(
    titles,
  );
});

test("sidebar has no Plans or Chats nav row", async ({ page }) => {
  await page.goto("/app");
  await expect(
    page.getByRole("link", { name: "Plans", exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("link", { name: "Chats", exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Plans", exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("navigation", { name: "Conversation history" }),
  ).toBeVisible();
  await expect(page.getByText("Chats and tasks")).toBeVisible();
});

test("history preview then show more", async ({ page }) => {
  const items = Array.from({ length: 12 }, (_, index) => ({
    ...conversation,
    id: `conv_${index}`,
    title: `Thread ${index + 1}`,
    // Newest first, strictly: the sidebar sorts by updated_at.
    updated_at: `2026-09-15T10:${String(59 - index).padStart(2, "0")}:00Z`,
  }));
  await page.route("**/api/backend/conversations**", async (route) => {
    if (route.request().method() === "GET") {
      await fulfillJson(route, conversationPage(items));
      return;
    }
    await route.fallback();
  });
  await page.goto("/app");
  await expect(
    page.getByRole("link", { name: "Thread 1", exact: true }),
  ).toBeVisible();
  await expect(page.getByRole("link", { name: "Thread 12" })).toHaveCount(0);
  await page.getByRole("button", { name: "Show more" }).click();
  await expect(page.getByRole("link", { name: "Thread 12" })).toBeVisible();
  const overflow = await page
    .getByRole("navigation", { name: "Conversation history" })
    .evaluate((node) => getComputedStyle(node).overflowY);
  expect(overflow).toMatch(/auto|scroll/u);
  await page.getByRole("button", { name: "Show less" }).click();
  await expect(page.getByRole("link", { name: "Thread 12" })).toHaveCount(0);
});

test("old /projects links redirect to /matters, and local projects carry over", async ({
  page,
}) => {
  await page.addInitScript(() => {
    // Saved before the rename, under the old key.
    if (localStorage.getItem("juris:user_e2e:matters") !== null) return;
    localStorage.setItem(
      "juris:user_e2e:projects",
      JSON.stringify({
        version: 1,
        data: [
          {
            id: "legacy_1",
            name: "Legacy tenancy matter",
            description: "",
            instructions: "",
            conversation_ids: [],
            document_ids: [],
            created_at: "2026-09-15T10:00:00Z",
            updated_at: "2026-09-15T10:00:00Z",
          },
        ],
      }),
    );
  });
  const response = await page.goto("/projects");
  expect(response?.url()).toMatch(/\/matters$/u);
  await expect(page).toHaveURL(/\/matters$/u);
  await expect(page.getByText("Legacy tenancy matter").first()).toBeVisible();
  expect(
    await page.evaluate(() => localStorage.getItem("juris:user_e2e:projects")),
  ).toBeNull();

  await page.goto("/projects/legacy_1");
  await expect(page).toHaveURL(/\/matters\/legacy_1$/u);
});

test("matters nav opens the list and pinned toggle persists", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 600 });
  await page.goto("/app");
  const matters = page.getByRole("link", { name: "Matters" });
  await matters.click();
  await expect(page).toHaveURL(/\/matters$/u);
  expect(conversationCreateCount).toBe(0);
  await expect(page.getByRole("button", { name: "New matter" })).toBeVisible();
  await page.getByRole("button", { name: "New matter" }).click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(
    page
      .getByRole("complementary", { name: "Workspace navigation" })
      .getByText("No matters yet"),
  ).toHaveCount(0);

  const pinnedHeader = page.getByRole("button", { name: "Pinned" });
  await expect(pinnedHeader).toHaveAttribute("aria-expanded", "true");
  await pinnedHeader.click();
  await expect(pinnedHeader).toHaveAttribute("aria-expanded", "false");
  const pinnedHeight = await page
    .getByRole("region", { name: "Pinned" })
    .evaluate((node) => {
      const body = node.querySelector("[id^='sidebar-section-']");
      return body ? body.getBoundingClientRect().height : -1;
    });
  expect(pinnedHeight).toBeLessThan(2);
  await page.reload();
  await expect(page.getByRole("button", { name: "Pinned" })).toHaveAttribute(
    "aria-expanded",
    "false",
  );

  await page.setViewportSize({ width: 1440, height: 1440 });
  await expect(page.getByRole("link", { name: "Matters" })).toHaveAttribute(
    "aria-current",
    "page",
  );
});

test("history scrolls at a short viewport and the profile stays pinned", async ({
  page,
}) => {
  const items = Array.from({ length: 42 }, (_, index) => ({
    ...conversation,
    id: `conv_scroll_${index}`,
    title: `Scroll thread ${index + 1}`,
    updated_at: "2026-09-15T10:00:00Z",
  }));
  await page.route("**/api/backend/conversations**", async (route) => {
    if (route.request().method() === "GET") {
      await fulfillJson(route, conversationPage(items));
      return;
    }
    await route.fallback();
  });
  await page.setViewportSize({ width: 1280, height: 600 });
  await page.goto("/app");
  await page.getByRole("button", { name: "Show more" }).click();
  const history = page.getByRole("navigation", {
    name: "Conversation history",
  });
  const metrics = await history.evaluate((node) => {
    const style = getComputedStyle(node);
    return {
      overflowY: style.overflowY,
      gutter: style.scrollbarGutter,
      scrollHeight: node.scrollHeight,
      clientHeight: node.clientHeight,
    };
  });
  expect(metrics.overflowY).toMatch(/auto|scroll/u);
  expect(metrics.gutter).toContain("stable");
  expect(metrics.scrollHeight).toBeGreaterThan(metrics.clientHeight);
  await expect(
    page.getByRole("button", { name: /legal researcher/iu }),
  ).toBeVisible();
  const profileBox = await page
    .getByRole("button", { name: /legal researcher/iu })
    .boundingBox();
  expect(profileBox).not.toBeNull();
  expect((profileBox?.y ?? 0) + (profileBox?.height ?? 0)).toBeLessThanOrEqual(
    600,
  );
});

test("row menus stay on screen for the first, middle, and last rows", async ({
  page,
}) => {
  const items = Array.from({ length: 42 }, (_, index) => ({
    ...conversation,
    id: `conv_menu_${index}`,
    title: `Menu thread ${index + 1}`,
    updated_at: "2026-09-15T10:00:00Z",
  }));
  await page.route("**/api/backend/conversations**", async (route) => {
    if (route.request().method() === "GET") {
      await fulfillJson(route, conversationPage(items));
      return;
    }
    await route.fallback();
  });
  await page.setViewportSize({ width: 1280, height: 600 });
  await page.goto("/app");
  await page.getByRole("button", { name: "Show more" }).click();
  const history = page.getByRole("navigation", {
    name: "Conversation history",
  });
  const names = ["Menu thread 1", "Menu thread 20", "Menu thread 42"];
  for (const name of names) {
    const row = history.getByRole("link", { name, exact: true });
    await row.scrollIntoViewIfNeeded();
    const before = await history.evaluate((node) => node.scrollTop);
    await history
      .getByRole("button", { name: `Actions for ${name}`, exact: true })
      .click();
    const menu = page.getByRole("menu", { name: `${name} actions` });
    await expect(menu).toBeVisible();
    const box = await menu.boundingBox();
    expect(box).not.toBeNull();
    expect(box!.y).toBeGreaterThanOrEqual(0);
    expect(box!.y + box!.height).toBeLessThanOrEqual(600);
    const after = await history.evaluate((node) => node.scrollTop);
    expect(after).toBe(before);
    await page.keyboard.press("Escape");
    await expect(
      history.getByRole("button", { name: `Actions for ${name}`, exact: true }),
    ).toBeFocused();
  }
});

test("library cards, layout toggle, upload, and empty state", async ({
  page,
}) => {
  await page.addInitScript(() => {
    localStorage.setItem(
      "juris:user_e2e:documents",
      JSON.stringify({
        version: 1,
        data: [
          {
            id: "doc_pdf",
            name: "Constitution extract.pdf",
            mime: "application/pdf",
            size: 4096,
            created_at: "2026-09-15T10:00:00Z",
            thumbnail_url:
              "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='40' height='30'%3E%3Crect width='40' height='30' fill='black'/%3E%3C/svg%3E",
            status: "ready",
            version: "1",
          },
          {
            id: "doc_txt",
            name: "Hearing notes.txt",
            mime: "text/plain",
            size: 128,
            created_at: "2026-09-14T10:00:00Z",
            status: "failed",
          },
        ],
      }),
    );
  });
  await page.goto("/library");
  await expect(page.getByRole("heading", { name: "Library" })).toBeVisible();
  await expect(page.getByText(/POST \/chat|Saved on this device/u)).toHaveCount(
    0,
  );
  await expect(page.getByRole("button", { name: "Upload" })).toBeVisible();
  const pdfCard = page.getByRole("link", { name: "Constitution extract.pdf" });
  await expect(pdfCard).toBeVisible();
  await expect(pdfCard.locator("img")).toBeVisible();
  await expect(page.getByText("Failed", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "List", exact: true }).click();
  await page.reload();
  await expect(
    page.getByRole("button", { name: "List", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  await page.getByLabel("Upload").setInputFiles({
    name: "memo.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("memo"),
  });
  await expect(page.getByRole("link", { name: "memo.txt" })).toBeVisible();
  await expect(page.getByText("Ready", { exact: true }).first()).toBeVisible();
});

test("library filters by type, searches, sorts, and pages", async ({
  page,
}) => {
  await page.addInitScript(() => {
    const docs = Array.from({ length: 26 }, (_, index) => ({
      id: `doc_${index}`,
      name: `Brief ${String(index).padStart(2, "0")}.pdf`,
      mime: "application/pdf",
      size: 1024,
      created_at: new Date(Date.UTC(2026, 8, 1, index)).toISOString(),
      status: "ready",
    }));
    docs.push({
      id: "doc_notes",
      name: "Hearing notes.txt",
      mime: "text/plain",
      size: 64,
      created_at: "2026-09-20T10:00:00Z",
      status: "ready",
    });
    localStorage.setItem(
      "juris:user_e2e:documents",
      JSON.stringify({ version: 1, data: docs }),
    );
  });
  await page.goto("/library");
  const cards = page
    .getByRole("list", { name: "Documents" })
    .getByRole("listitem");
  const filters = page.getByRole("group", { name: "Filter by type" });
  await expect(filters.getByRole("button")).toHaveText([
    "All27",
    "PDF26",
    "Text1",
  ]);
  // 24 a page; the newest first.
  await expect(cards).toHaveCount(24);
  await expect(cards.first()).toContainText("Hearing notes.txt");
  await page.getByRole("button", { name: "Show more (3)" }).click();
  await expect(cards).toHaveCount(27);

  await filters.getByRole("button", { name: /^Text/u }).click();
  await expect(filters.getByRole("button", { name: /^Text/u })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await expect(cards).toHaveCount(1);
  await filters.getByRole("button", { name: /^All/u }).click();

  await page.getByLabel("Search documents").fill("brief 0");
  await expect(cards).toHaveCount(10);
  await page.getByLabel("Sort documents").selectOption("name");
  await expect(cards.first()).toContainText("Brief 00.pdf");
  await page.getByLabel("Search documents").fill("no such file");
  await expect(page.getByText("No documents match that search.")).toBeVisible();
});

test("a library card's menu opens, renames, and downloads", async ({
  page,
}) => {
  await page.addInitScript(() => {
    localStorage.setItem(
      "juris:user_e2e:documents",
      JSON.stringify({
        version: 1,
        data: [
          {
            id: "doc_a",
            name: "Act.txt",
            mime: "text/plain",
            size: 3,
            created_at: "2026-09-20T10:00:00Z",
            status: "ready",
          },
        ],
      }),
    );
  });
  await page.goto("/library");
  await page.getByRole("button", { name: "Actions for Act.txt" }).click();
  await expect(page.getByRole("menu").getByRole("menuitem")).toHaveText([
    "Open",
    "Rename",
    "Download",
    "Add to matter",
    "Delete",
  ]);
  await page.getByRole("menuitem", { name: "Rename" }).click();
  await page.getByLabel("Document name").fill("Act 2000.txt");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(
    page.getByRole("link", { name: /Act 2000\.txt/u }),
  ).toBeVisible();

  await page.getByRole("button", { name: "Actions for Act 2000.txt" }).click();
  await page.getByRole("menuitem", { name: "Download" }).click();
  // Stored without its bytes, so there is nothing to save yet.
  await expect(page.getByText("Download isn't available yet.")).toBeVisible();
});

test("library empty state offers upload", async ({ page }) => {
  await page.goto("/library");
  await expect(page.getByText("No documents yet")).toBeVisible();
  await expect(page.getByLabel("Upload a document")).toBeAttached();
});

test("conversation row menu portals and works in a short viewport", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 600 });
  await page.goto("/app");
  const trigger = page.getByRole("button", {
    name: /Actions for Article 21/u,
  });
  await trigger.click();
  const menu = page.getByRole("menu", { name: "Article 21 research actions" });
  await expect(menu).toBeVisible();
  const clipped = await menu.evaluate((node) => {
    const rect = node.getBoundingClientRect();
    return rect.bottom > window.innerHeight + 1 || rect.top < -1;
  });
  expect(clipped).toBe(false);
  await page.keyboard.press("Escape");
  await expect(trigger).toBeFocused();
});

for (const [name, days, purge] of [
  [
    "says when the chat goes for good",
    45,
    " It will be deleted from Juris AI after 45 days.",
  ],
  ["promises no date while nothing is purged", null, ""],
] as const) {
  test(`the delete dialog ${name}`, async ({ page }) => {
    await page.route("**/api/backend/capabilities", (route) =>
      fulfillJson(route, {
        rag: "enabled",
        routing_provider: "default",
        answer_provider: "groq",
        memory: true,
        can_manage_settings: false,
        llm_user_overrides: false,
        conversation_purge_days: days,
      }),
    );
    const loaded = page.waitForResponse("**/api/backend/capabilities");
    await page.goto("/app");
    await loaded;
    await page.getByRole("button", { name: /Actions for Article 21/u }).click();
    await page.getByRole("menuitem", { name: "Delete" }).click();

    await expect(
      page.getByRole("dialog", { name: "Delete this conversation?" }),
    ).toContainText(
      `It leaves your sidebar now, and you can't reopen it.${purge} Memories saved from it are kept. You can delete them in Settings → Memory.`,
    );
  });
}

for (const [name, reply, notice] of [
  [
    "says when a message from it may have been sent",
    {
      status: 200,
      body: {
        success: true,
        data: {
          unconfirmed_sends: [
            {
              approval_id: "appr_1",
              tool_name: "email_send",
              send_outcome: "unknown",
            },
          ],
        },
      },
    },
    true,
  ],
  ["says nothing more otherwise", { status: 204 }, false],
] as const) {
  test(`deleting a conversation ${name}`, async ({ page }) => {
    await page.route(
      `**/api/backend/conversations/${conversation.id}`,
      async (route) => {
        if (route.request().method() !== "DELETE") return route.fallback();
        await route.fulfill({
          status: reply.status,
          contentType: "application/json",
          body: "body" in reply ? JSON.stringify(reply.body) : undefined,
        });
      },
    );
    await page.goto("/app");
    await page.getByRole("button", { name: /Actions for Article 21/u }).click();
    await page.getByRole("menuitem", { name: "Delete" }).click();
    await page.getByRole("button", { name: "Delete", exact: true }).click();

    await expect(page.getByText("Conversation deleted.")).toBeVisible();
    const text = page.getByText(
      "A message from this chat may have been sent. Check whether it arrived.",
    );
    if (notice) await expect(text).toBeVisible();
    else await expect(text).toHaveCount(0);
  });
}
