import type { Page, Route } from "@playwright/test";

import type { MemoryItem } from "@/types/api";

import { expect, test } from "../support/api-guard";

/**
 * Add, edit and clear-all on /settings/memory against a stateful mock of the
 * memory API (POST/PATCH /memory/items, DELETE /memory/items), plus the two
 * refusals the editor handles: memory off (409 MEMORY_DISABLED) and text the
 * server rejects (422).
 */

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

const NOW = "2026-09-15T10:00:00Z";

function memory(id: string, content: string, kind: MemoryItem["kind"] = "fact") {
  return {
    id,
    kind,
    content,
    status: "active",
    confidence: 1,
    last_used_at: NOW,
    created_at: NOW,
  } satisfies MemoryItem;
}

interface MockState {
  enabled: boolean;
  items: MemoryItem[];
  /** The server turns memory off before the next write (another tab). */
  disableOnNextWrite: boolean;
  requests: { method: string; path: string; body: unknown }[];
}

function json(route: Route, data: unknown, status = 200) {
  return route.fulfill({
    status,
    contentType: "application/json",
    body: JSON.stringify({ success: true, data, metadata: {} }),
  });
}

function error(route: Route, status: number, code: string, message: string) {
  return route.fulfill({
    status,
    contentType: "application/json",
    body: JSON.stringify({ success: false, error: { code, message } }),
  });
}

async function mockMemoryApi(page: Page, initial: MemoryItem[] = []) {
  const state: MockState = {
    enabled: true,
    items: [...initial],
    disableOnNextWrite: false,
    requests: [],
  };
  let next = 1;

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
  await page.route("**/api/auth/me", (route) => json(route, user));
  await page.route("**/api/backend/**", async (route) => {
    const request = route.request();
    const method = request.method();
    const path = new URL(request.url()).pathname.replace("/api/backend", "");
    const body = request.postData() ? (JSON.parse(request.postData()!) as unknown) : null;
    if (path.startsWith("/memory/items") && method !== "GET") {
      state.requests.push({ method, path, body });
    }

    if (path === "/memory/settings") {
      return json(route, { enabled: state.enabled, consent_updated_at: NOW });
    }
    if (path === "/memory/items" && method === "GET") {
      return json(route, {
        items: state.items,
        pagination: { offset: 0, limit: 50, total: state.items.length, has_more: false },
      });
    }
    if ((method === "POST" || method === "PATCH") && state.disableOnNextWrite) {
      state.enabled = false;
      return error(
        route,
        409,
        "MEMORY_DISABLED",
        "Memory is off. Turn it on in the memory settings to add or edit memories.",
      );
    }
    if (path === "/memory/items" && method === "POST") {
      const { content, kind } = body as { content: string; kind: MemoryItem["kind"] };
      if (/\b[A-Z]{5}\d{4}[A-Z]\b/u.test(content)) {
        return error(
          route,
          422,
          "MEMORY_CONTENT_REJECTED",
          "This memory can't be saved: it looks like it contains an identifier, contact details or a person's or organization's name.",
        );
      }
      const created = memory(`mem_${next++}`, content, kind);
      state.items = [created, ...state.items];
      return json(route, created, 201);
    }
    if (path === "/memory/items" && method === "DELETE") {
      state.items = [];
      return route.fulfill({ status: 204, body: "" });
    }
    const id = path.replace("/memory/items/", "");
    const found = state.items.find((item) => item.id === id);
    if (path.startsWith("/memory/items/") && method === "GET") {
      return found ? json(route, found) : error(route, 404, "RESOURCE_NOT_FOUND", "Memory not found.");
    }
    if (path.startsWith("/memory/items/") && method === "PATCH" && found) {
      const patch = body as Partial<Pick<MemoryItem, "content" | "kind">>;
      Object.assign(found, patch);
      return json(route, found);
    }
    if (path === "/capabilities") {
      return json(route, {
        rag: true,
        routing_provider: "default",
        answer_provider: "groq",
        memory: true,
        can_manage_settings: false,
        llm_user_overrides: false,
        llm_user_api_keys: false,
        llm_key_storage_configured: true,
      });
    }
    if (path === "/conversations") {
      return json(route, {
        items: [],
        pagination: { offset: 0, limit: 20, total: 0, has_more: false },
      });
    }
    return route.fulfill({ status: 404, body: "Unhandled mock route" });
  });

  return state;
}

test("add a memory as one fact with a kind", async ({ page }) => {
  const state = await mockMemoryApi(page);
  await page.goto("/settings/memory");

  await page.getByRole("button", { name: "Add memory" }).click();
  // One field in http mode: the server stores a single line.
  await expect(page.getByLabel("Memory title")).toHaveCount(0);
  await page.getByLabel("Memory text").fill("Prefers answers that cite the article number");
  await page.getByLabel("Memory kind").selectOption("preference");
  await page.getByRole("button", { name: "Save" }).click();

  await expect(page).toHaveURL(/\/settings\/memory\/mem_1/u);
  await expect(
    page.getByRole("heading", { name: "Prefers answers that cite the article number" }),
  ).toBeVisible();
  expect(state.requests).toEqual([
    {
      method: "POST",
      path: "/memory/items",
      body: { content: "Prefers answers that cite the article number", kind: "preference" },
    },
  ]);
});

test("a memory over the length limit can't be saved", async ({ page }) => {
  await mockMemoryApi(page);
  await page.goto("/settings/memory");

  await page.getByRole("button", { name: "Add memory" }).click();
  await page.getByLabel("Memory text").fill("word ".repeat(61));

  await expect(page.getByText("304 / 300")).toBeVisible();
  await expect(page.getByRole("button", { name: "Save" })).toBeDisabled();
});

test("edit a memory's text and kind", async ({ page }) => {
  const state = await mockMemoryApi(page, [memory("mem_a", "Prefers short answers")]);
  await page.goto("/settings/memory/mem_a");

  await page.getByRole("button", { name: "Edit" }).click();
  const field = page.getByLabel("Memory text");
  await expect(field).toHaveValue("Prefers short answers");
  await field.fill("Prefers detailed answers with headings");
  await page.getByLabel("Memory kind").selectOption("profile");
  await page.getByRole("button", { name: "Save" }).click();

  await expect(
    page.getByRole("heading", { name: "Prefers detailed answers with headings" }),
  ).toBeVisible();
  expect(state.requests).toEqual([
    {
      method: "PATCH",
      path: "/memory/items/mem_a",
      body: { content: "Prefers detailed answers with headings", kind: "profile" },
    },
  ]);
});

test("clear all memory deletes every item and leaves memory on", async ({ page }) => {
  const state = await mockMemoryApi(page, [
    memory("mem_a", "Prefers short answers"),
    memory("mem_b", "Works mostly on tax matters", "profile"),
  ]);
  await page.goto("/settings/memory");
  await expect(page.getByRole("link", { name: /Prefers short answers/u })).toBeVisible();

  await page.getByRole("button", { name: "Clear all memory" }).click();
  await page.getByRole("button", { name: "Clear all", exact: true }).click();

  await expect(page.getByText("No saved memories yet.")).toBeVisible();
  await expect(page.getByRole("switch", { name: "Use memory in conversations" })).toBeChecked();
  // One DELETE /memory/items, no settings round-trip.
  expect(state.requests).toEqual([{ method: "DELETE", path: "/memory/items", body: null }]);
});

test("a rejected memory shows the server's message in the form", async ({ page }) => {
  await mockMemoryApi(page);
  await page.goto("/settings/memory");

  await page.getByRole("button", { name: "Add memory" }).click();
  await page.getByLabel("Memory text").fill("My PAN is ABCDE1234F");
  await page.getByRole("button", { name: "Save" }).click();

  await expect(page.getByText(/it looks like it contains an identifier/u)).toBeVisible();
  // The form stays open with the text, so it can be fixed.
  await expect(page.getByLabel("Memory text")).toHaveValue("My PAN is ABCDE1234F");
});

test("saving while memory is off says so and links to the settings", async ({ page }) => {
  const state = await mockMemoryApi(page);
  await page.goto("/settings/memory");

  await page.getByRole("button", { name: "Add memory" }).click();
  await page.getByLabel("Memory text").fill("Prefers short answers");
  state.disableOnNextWrite = true;
  await page.getByRole("button", { name: "Save" }).click();

  await expect(page.getByText("Memory is off", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Memory settings" })).toBeVisible();
  // The page catches up with the server: the switch shows memory off.
  await expect(
    page.getByRole("switch", { name: "Use memory in conversations" }),
  ).not.toBeChecked();
});
