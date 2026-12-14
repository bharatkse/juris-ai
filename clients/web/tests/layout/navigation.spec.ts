import { HIDDEN_SETTINGS_PAGES, SETTINGS_NAV } from "../../src/config/navigation";
import { expect, settle, test } from "./fixtures";

const ERROR_TEXT = /something went wrong|page not found|could not be found|^not found$/iu;

const SOURCES = [
  { page: "/app", nav: { role: "complementary" as const, name: "Workspace navigation" } },
  { page: "/settings/profile", nav: { role: "navigation" as const, name: "Settings" } },
];

test.beforeEach(({ page }) => {
  // The nav link set is the same at every size; check it once per theme at 1440.
  test.skip((page.viewportSize()?.width ?? 0) !== 1440, "checked at 1440");
});

for (const source of SOURCES) {
  test(`every ${source.nav.name} link renders`, async ({ page, signIn }) => {
    await signIn();
    await page.goto(source.page);
    await settle(page);
    const hrefs = await page
      .getByRole(source.nav.role, { name: source.nav.name })
      .getByRole("link")
      .evaluateAll((links) => [
        ...new Set(
          links
            .map((link) => link.getAttribute("href"))
            .filter((href): href is string => Boolean(href?.startsWith("/"))),
        ),
      ]);
    expect(hrefs.length).toBeGreaterThan(3);

    for (const href of hrefs) {
      const response = await page.goto(href);
      expect.soft(response?.status(), href).toBeLessThan(400);
      await settle(page);
      const headings = await page.locator("h1").allTextContents();
      expect.soft(headings, `${href}: one h1`).toHaveLength(1);
      expect.soft(headings.filter((h) => ERROR_TEXT.test(h.trim())), `${href}: no error page`).toEqual([]);
    }
  });
}

test("every profile menu link renders", async ({ page, signIn }) => {
  await signIn();
  await page.goto("/app");
  await settle(page);
  await page
    .getByRole("complementary", { name: "Workspace navigation" })
    .getByRole("button", { name: /Asha Rao/u })
    .click();
  const hrefs = await page
    .getByRole("menu", { name: "Account" })
    .locator("a[href^='/']")
    .evaluateAll((links) => links.map((link) => link.getAttribute("href")!));
  expect(hrefs.length).toBeGreaterThan(0);
  for (const href of hrefs) {
    const response = await page.goto(href);
    expect.soft(response?.status(), href).toBeLessThan(400);
    await settle(page);
    const headings = await page.locator("h1").allTextContents();
    expect.soft(headings, `${href}: one h1`).toHaveLength(1);
  }
});

test("hidden settings pages return 404 and are not linked", async ({ page, signIn }) => {
  const hidden = SETTINGS_NAV.filter((item) => HIDDEN_SETTINGS_PAGES.has(item.id));
  expect(hidden.length, "HIDDEN_SETTINGS_PAGES ids are in SETTINGS_NAV").toBe(
    HIDDEN_SETTINGS_PAGES.size,
  );
  await signIn();
  await page.goto("/settings/profile");
  await settle(page);
  for (const item of hidden) {
    await expect(page.locator(`a[href="${item.href}"]`), item.href).toHaveCount(0);
  }
  for (const item of hidden) {
    const response = await page.goto(item.href);
    expect.soft(response?.status(), item.href).toBe(404);
  }
});
