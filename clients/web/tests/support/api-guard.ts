import { expect, test as base } from "@playwright/test";

/**
 * The e2e and layout suites import `test` from here. An auto fixture routes all
 * `/api/**` requests the spec did not mock to a 500 and fails the test with the
 * list, so no test ever reaches a live backend (a 401 from one redirects to
 * /login and fails far from the cause).
 *
 * Page routes take precedence over this context route, and `route.fallback()`
 * in a spec's handler falls through to it: only unmocked calls land here.
 */
export const test = base.extend<{ unmockedApiCalls: string[] }>({
  unmockedApiCalls: [
    async ({ context }, provide) => {
      const calls: string[] = [];
      await context.route(
        (url) => url.pathname.startsWith("/api/"),
        async (route) => {
          const request = route.request();
          const call = `${request.method()} ${new URL(request.url()).pathname}`;
          calls.push(call);
          await route.fulfill({
            status: 500,
            contentType: "application/json",
            body: JSON.stringify({
              success: false,
              error: { code: "UNMOCKED_API", message: `Unmocked ${call}` },
            }),
          });
        },
      );
      await provide(calls);
      expect([...new Set(calls)], "unmocked /api calls").toEqual([]);
    },
    { auto: true },
  ],
});

export { expect };
