import type { Page } from "@playwright/test";

import { expect, settle, test } from "./fixtures";
import { WORKSPACE_ROUTES } from "./routes";

const PINNED_PX = 8;

async function profileGap(page: Page) {
  const trigger = page
    .getByRole("complementary", { name: "Workspace navigation" })
    .getByRole("button", { name: /Asha Rao/u });
  const box = await trigger.boundingBox();
  expect(box, "profile trigger visible").not.toBeNull();
  const height = page.viewportSize()?.height ?? 0;
  return { gap: height - (box!.y + box!.height), y: Math.round(box!.y) };
}

test.describe("profile stays pinned to the bottom of the sidebar", () => {
  test.beforeEach(({ page }) => {
    // Below md the sidebar is a drawer and the profile lives in the header.
    test.skip((page.viewportSize()?.width ?? 0) < 768, "desktop sidebar only");
  });

  for (const route of WORKSPACE_ROUTES) {
    test(`${route.name} (${route.path})`, async ({ page, signIn }) => {
      await signIn();
      await page.goto(route.path);
      await settle(page);

      const expanded = await profileGap(page);
      expect(expanded.gap, "expanded").toBeLessThanOrEqual(PINNED_PX);

      await page.getByRole("button", { name: "Collapse sidebar" }).click();
      const collapsed = await profileGap(page);
      expect(collapsed.gap, "collapsed").toBeLessThanOrEqual(PINNED_PX);
      expect(Math.abs(collapsed.y - expanded.y), "same height after toggle").toBeLessThanOrEqual(1);

      const target = route.path.startsWith("/projects") ? "Library" : "Projects";
      await page
        .getByRole("complementary", { name: "Workspace navigation" })
        .getByRole("link", { name: target, exact: true })
        .click();
      await page.waitForURL(target === "Library" ? /\/library$/u : /\/projects$/u);
      await settle(page);
      const afterRoute = await profileGap(page);
      expect(afterRoute.gap, "collapsed, after a route change").toBeLessThanOrEqual(PINNED_PX);
      expect(afterRoute.y, "stable after a route change").toBe(collapsed.y);

      await page.getByRole("button", { name: "Expand sidebar" }).click();
      const reopened = await profileGap(page);
      expect(reopened.gap, "expanded again").toBeLessThanOrEqual(PINNED_PX);
      expect(reopened.y, "stable after expanding").toBe(expanded.y);
    });
  }
});
