import type { Page } from "@playwright/test";

import { expect, settle, test } from "./fixtures";

/**
 * One page layout everywhere: every main page's content edges use the
 * Chambers' left/right padding (PageContainer, or `data-page-gutter` on a
 * full-bleed view's content edges). Runs once, at the two widths that
 * matter (mobile and desktop), in the 1440-light project only.
 */
const WIDTHS = [375, 1280] as const;

/** Each main page and its name (the document title, and the h1 unless `h1` says otherwise). */
const PAGES: readonly { path: string; name: string; h1?: string }[] = [
  { path: "/chambers", name: "Chambers" },
  {
    path: "/app",
    name: "New conversation",
    h1: "What do you want to work on?",
  },
  { path: "/app/c/t1", name: "Article 21 research" },
  { path: "/app/approvals", name: "Approvals" },
  { path: "/library", name: "Library" },
  {
    path: "/library/doc1",
    name: "Central Civil Services (Conduct) Rules 1964.pdf",
  },
  { path: "/matters", name: "Matters" },
  {
    path: "/matters/p1",
    name: "Service law matters with a deliberately long matter name for truncation",
  },
  { path: "/settings/profile", name: "Profile" },
  { path: "/settings/general", name: "General" },
  { path: "/settings/appearance", name: "Appearance" },
  { path: "/settings/memory", name: "Memory" },
  { path: "/settings/privacy", name: "Data & privacy" },
  { path: "/settings/usage", name: "Usage" },
  { path: "/settings/models", name: "Models" },
  { path: "/settings/system", name: "System" },
  { path: "/settings/help", name: "Help" },
  { path: "/settings/admin", name: "Admin" },
];

test.beforeEach(({}, info) => {
  test.setTimeout(120_000);
  test.skip(
    info.project.name !== "1440-light",
    "width-independent project: runs once",
  );
});

/** Left/right padding of every visible content box on the page. */
async function contentPadding(page: Page) {
  return page.evaluate(() =>
    [
      ...document.querySelectorAll<HTMLElement>(
        "[data-page-container], [data-page-gutter]",
      ),
    ]
      .filter((el) => el.getClientRects().length > 0)
      .map((el) => {
        const style = getComputedStyle(el);
        return `${style.paddingLeft} ${style.paddingRight}`;
      }),
  );
}

for (const width of WIDTHS) {
  test(`content padding matches Chambers at ${width}px`, async ({
    page,
    signIn,
  }) => {
    await signIn();
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/chambers");
    await settle(page);
    const [chambers] = await contentPadding(page);
    expect(chambers, "Chambers padding").toBe(
      width < 640 ? "16px 16px" : "32px 32px",
    );

    for (const { path } of PAGES) {
      await page.goto(path);
      await settle(page);
      const boxes = await contentPadding(page);
      expect.soft(boxes.length, `${path}: a content box`).toBeGreaterThan(0);
      expect
        .soft(
          boxes.filter((box) => box !== chambers),
          `${path}: padding other than Chambers'`,
        )
        .toEqual([]);
    }
  });
}

/**
 * How often the page's name is rendered where a page title could go: the
 * content area and the top bar. Side navigation (the sidebar, the settings
 * nav) lists pages and is left out.
 */
async function nameCount(page: Page, name: string) {
  return page.evaluate((name) => {
    const scopes = [
      document.getElementById("main-content"),
      ...document.querySelectorAll("body header"),
    ].filter((el): el is Element => el !== null);
    const seen = new Set<Element>();
    for (const scope of scopes) {
      for (const el of [scope, ...scope.querySelectorAll("*")]) {
        if (el.closest("aside, nav") || el.getClientRects().length === 0)
          continue;
        const own = [...el.childNodes]
          .filter((node) => node.nodeType === Node.TEXT_NODE)
          .map((node) => node.textContent ?? "")
          .join("")
          .trim();
        if (own === name) seen.add(el);
      }
    }
    return seen.size;
  }, name);
}

for (const width of WIDTHS) {
  test(`each page shows its name once at ${width}px`, async ({
    page,
    signIn,
  }) => {
    await signIn();
    await page.setViewportSize({ width, height: 900 });
    for (const { path, name, h1 = name } of PAGES) {
      await page.goto(path);
      await settle(page);
      await expect
        .soft(page.locator("h1:visible"), `${path}: one h1`)
        .toHaveText([h1]);
      expect
        .soft(await nameCount(page, h1), `${path}: "${h1}" rendered once`)
        .toBe(1);
      await expect
        .soft(page, `${path}: document title`)
        .toHaveTitle(`${name} | Juris AI`);
    }
  });
}

test("the old /dashboard URL redirects to /chambers", async ({
  page,
  signIn,
}) => {
  await signIn();
  await page.goto("/dashboard");
  await expect(page).toHaveURL(/\/chambers$/u);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText([
    "Chambers",
  ]);
  await expect(
    page
      .getByRole("complementary", { name: "Workspace navigation" })
      .getByRole("link", { name: "Chambers" }),
  ).toBeVisible();
});
