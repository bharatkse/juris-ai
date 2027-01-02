import type { Page, Route } from "@playwright/test";

import { expect, test as guarded } from "../support/api-guard";
import {
  adminSettings,
  capabilities,
  conversations,
  llmDefaults,
  llmProviders,
  localStores,
  memoryItem,
  messages,
  myLlmSettings,
  myUsage,
  NOW,
  quotaSettings,
  user,
  userUsage,
} from "./data";

export type Theme = "light" | "dark";

/**
 * Everything the mocked backend and the device-local stores serve. The layout
 * suite uses `layoutDataset` (edge cases: long names, long lines); the README
 * screenshots (`tests/readme/`) pass their own with `test.use({ dataset })`.
 */
export interface Dataset {
  now: Date;
  user: { id: string } & Record<string, unknown>;
  conversations: readonly ({ id: string } & Record<string, unknown>)[];
  /** Message history by conversation id; others have none. */
  messages: Readonly<Record<string, readonly unknown[]>>;
  capabilities: Record<string, unknown>;
  memoryItems: readonly ({ id: string } & Record<string, unknown>)[];
  adminSettings: readonly unknown[];
  /** Device-local stores (`juris:{uid}:{feature}`), version-1 envelopes. */
  localStores: Readonly<Record<string, unknown>>;
}

export const layoutDataset: Dataset = {
  now: NOW,
  user,
  conversations,
  messages: { t1: messages },
  capabilities,
  memoryItems: [memoryItem],
  adminSettings,
  localStores,
};

export interface LayoutOptions {
  /** Theme stored before the first paint (`juris-theme`). */
  theme: Theme;
  /** Data the mocked backend serves (default: the layout fixtures). */
  dataset: Dataset;
}

interface LayoutFixtures {
  /** Sign in (cookie + mocked backend) and seed device-local data. */
  signIn: () => Promise<void>;
}

function envelope(data: unknown, status = 200) {
  return {
    status,
    contentType: "application/json",
    body: JSON.stringify({ success: true, data, metadata: {} }),
  };
}

function page_<T>(items: readonly T[]) {
  return {
    items,
    pagination: { offset: 0, limit: 20, total: items.length, has_more: false },
  };
}

/**
 * Answers every backend call the app makes for the fixed data set. Anything
 * else falls through to the api-guard catch-all, which fails the test.
 */
async function mockBackend(page: Page, signedIn: () => boolean, data: Dataset) {
  const { user, conversations, capabilities, adminSettings } = data;
  await page.route(
    (url) => url.pathname.startsWith("/api/"),
    async (route: Route) => {
      const request = route.request();
      const method = request.method();
      const path = new URL(request.url()).pathname;
      const backend = path.replace(/^\/api\/backend/u, "");

      if (path === "/api/auth/me") {
        return signedIn()
          ? route.fulfill(envelope(user))
          : route.fulfill({
              status: 401,
              contentType: "application/json",
              body: JSON.stringify({
                success: false,
                error: { code: "AUTH_REQUIRED", message: "Sign in." },
              }),
            });
      }
      if (path === "/api/auth/login" && method === "POST") {
        return route.fulfill(envelope({ authenticated: true, user }));
      }
      if (path === "/api/auth/register" && method === "POST") {
        return route.fulfill(envelope({ authenticated: true, user }, 201));
      }
      if (path === "/api/auth/logout") {
        return route.fulfill(envelope({ authenticated: false }));
      }
      if (!path.startsWith("/api/backend/") || method !== "GET") {
        return route.fallback();
      }
      if (backend === "/conversations") return route.fulfill(envelope(page_(conversations)));
      const conversation = conversations.find((c) => backend === `/conversations/${c.id}`);
      if (conversation) return route.fulfill(envelope(conversation));
      const history = /^\/conversations\/([^/]+)\/messages$/u.exec(backend);
      if (history) {
        return route.fulfill(envelope(page_(data.messages[history[1]] ?? [])));
      }
      if (backend === "/connections") {
        return route.fulfill(
          envelope({ integrations: [{ integration: "gmail", available: true }] }),
        );
      }
      if (backend === "/capabilities") return route.fulfill(envelope(capabilities));
      if (backend === "/memory/settings") {
        return route.fulfill(
          envelope({
            enabled: true,
            consent_updated_at: "2026-09-01T00:00:00Z",
          }),
        );
      }
      if (backend === "/memory/items") return route.fulfill(envelope(page_(data.memoryItems)));
      const item = data.memoryItems.find((m) => backend === `/memory/items/${m.id}`);
      if (item) return route.fulfill(envelope(item));
      if (backend === "/admin/settings") return route.fulfill(envelope(adminSettings));
      if (backend === "/me/usage") return route.fulfill(envelope(myUsage));
      if (backend === "/admin/settings/quota") return route.fulfill(envelope(quotaSettings));
      if (backend === "/admin/usage/users") return route.fulfill(envelope(userUsage));
      if (backend === "/settings/llm/providers") return route.fulfill(envelope(llmProviders));
      if (backend === "/settings/llm/defaults") return route.fulfill(envelope(llmDefaults));
      if (backend === "/me/settings/llm") return route.fulfill(envelope(myLlmSettings));
      if (backend === "/health") {
        return route.fulfill(envelope({ status: "ok", service: "juris-ai" }));
      }
      if (backend === `/users/${user.id}`) return route.fulfill(envelope(user));
      return route.fallback();
    },
  );
}

export const test = guarded.extend<LayoutOptions & LayoutFixtures>({
  theme: ["light", { option: true }],
  dataset: [layoutDataset, { option: true }],

  page: async ({ page, theme, dataset }, provide) => {
    await page.clock.setFixedTime(dataset.now);
    await page.addInitScript(
      ({ theme, uid, stores }) => {
        localStorage.setItem("juris-theme", theme);
        for (const [feature, data] of Object.entries(stores)) {
          localStorage.setItem(`juris:${uid}:${feature}`, JSON.stringify({ version: 1, data }));
        }
      },
      { theme, uid: dataset.user.id, stores: dataset.localStores },
    );
    await provide(page);
  },

  signIn: async ({ page, context, dataset }, provide) => {
    let signedIn = false;
    await mockBackend(page, () => signedIn, dataset);
    await provide(async () => {
      signedIn = true;
      const { hostname } = new URL(test.info().project.use.baseURL ?? "http://127.0.0.1");
      await context.addCookies([
        {
          name: "juris_access_token",
          value: "layout-access-token",
          domain: hostname,
          path: "/",
          httpOnly: true,
          sameSite: "Lax",
        },
      ]);
    });
  },
});

/** Wait for data, fonts and skeletons; freeze animations and the caret. */
export async function settle(page: Page) {
  // Redirect routes (/app/documents → /library) may still be navigating:
  // wait until the URL holds still, then read the page.
  for (let attempt = 0; ; attempt += 1) {
    const url = page.url();
    await page.waitForLoadState("networkidle");
    try {
      await page.evaluate(() => document.fonts.ready.then(() => undefined));
      if (page.url() === url || attempt >= 5) break;
    } catch (error) {
      if (attempt >= 3) throw error;
    }
  }
  await expect(page.locator('[aria-busy="true"]')).toHaveCount(0);
  await page.addStyleTag({
    content:
      "*,*::before,*::after{animation:none!important;transition:none!important;caret-color:transparent!important}",
  });
}

export { expect };
