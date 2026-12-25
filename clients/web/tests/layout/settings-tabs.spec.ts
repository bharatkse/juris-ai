import type { Page } from "@playwright/test";

import { expect, settle, test } from "./fixtures";

/**
 * Usage, Models and System stay separate pages; each groups its sections
 * into tabs held in the URL (`?tab=`). The fixture user may manage
 * settings, so every tab shows.
 */
const PAGES = [
  {
    path: "/settings/usage",
    title: "Usage",
    tabs: [
      ["overview", "Overview"],
      ["today", "Today"],
      ["limits", "Limits"],
      ["users", "By user"],
    ],
  },
  {
    path: "/settings/models",
    title: "Models",
    tabs: [
      ["mine", "My models"],
      ["defaults", "Defaults"],
      ["keys", "API keys"],
    ],
  },
  {
    path: "/settings/system",
    title: "System",
    tabs: [
      ["retrieval", "Retrieval"],
      ["routing", "Routing"],
      ["local", "Local model"],
      ["tuning", "Local tuning"],
    ],
  },
] as const;

test.beforeEach(async ({ signIn }, info) => {
  test.skip(
    info.project.name !== "1440-light",
    "behaviour at set sizes: runs once",
  );
  test.setTimeout(90_000);
  await signIn();
});

/** What scrolls: the document, the settings <main>, or anything but a data table. */
function overflow(page: Page) {
  return page.evaluate(() => {
    const root = document.documentElement;
    const main = document.getElementById("main-content")!;
    const others = [
      ...document.querySelectorAll<HTMLElement>("#main-content *"),
    ]
      .filter((el) => {
        const { overflowY } = getComputedStyle(el);
        return (
          (overflowY === "auto" || overflowY === "scroll") &&
          el.scrollHeight > el.clientHeight + 1 &&
          !el.hasAttribute("data-scroll-table")
        );
      })
      .map((el) => el.tagName);
    return {
      document: root.scrollHeight - root.clientHeight,
      main: main.scrollHeight - main.clientHeight,
      others,
    };
  });
}

for (const settingsPage of PAGES) {
  test(`${settingsPage.title}: the first tab by default, each tab by URL`, async ({
    page,
  }) => {
    await page.goto(settingsPage.path);
    await settle(page);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText([
      settingsPage.title,
    ]);
    await expect(page.getByRole("tab")).toHaveText(
      settingsPage.tabs.map(([, label]) => label),
    );
    await expect(page.getByRole("tab", { selected: true })).toHaveText([
      settingsPage.tabs[0][1],
    ]);

    for (const [id, label] of settingsPage.tabs) {
      await page.goto(`${settingsPage.path}?tab=${id}`);
      await settle(page);
      await expect(page.getByRole("tab", { selected: true }), id).toHaveText([
        label,
      ]);
      await expect(page.getByRole("tabpanel", { name: label })).toBeVisible();
    }
    await page.goto(`${settingsPage.path}?tab=unknown`);
    await expect(page.getByRole("tab", { selected: true })).toHaveText([
      settingsPage.tabs[0][1],
    ]);
  });

  test(`${settingsPage.title}: clicking a tab sets ?tab=, Back restores it`, async ({
    page,
  }) => {
    await page.goto(settingsPage.path);
    await settle(page);
    const [, second] = settingsPage.tabs;
    await page.getByRole("tab", { name: second[1] }).click();
    await expect(page).toHaveURL(new RegExp(`\\?tab=${second[0]}$`, "u"));
    await expect(page.getByRole("tab", { selected: true })).toHaveText([
      second[1],
    ]);
    await page.goBack();
    await expect(page.getByRole("tab", { selected: true })).toHaveText([
      settingsPage.tabs[0][1],
    ]);
  });

  test(`${settingsPage.title}: every tab fits 1280×800 without a page scrollbar`, async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    for (const [id] of settingsPage.tabs) {
      await page.goto(`${settingsPage.path}?tab=${id}`);
      await settle(page);
      const state = await overflow(page);
      expect
        .soft(state.document, `${id}: document scroll`)
        .toBeLessThanOrEqual(0);
      expect.soft(state.main, `${id}: page scroll`).toBeLessThanOrEqual(0);
      expect
        .soft(state.others, `${id}: scrollers other than a data table`)
        .toEqual([]);
    }
  });
}

test("tabs work from the keyboard with a visible focus ring", async ({
  page,
}) => {
  await page.goto("/settings/system");
  await settle(page);
  const tab = (name: string) => page.getByRole("tab", { name, exact: true });
  await tab("Retrieval").focus();
  await page.keyboard.press("ArrowRight");
  await expect(tab("Routing")).toBeFocused();
  // Manual activation: focus alone doesn't switch.
  await expect(page).toHaveURL(/\/settings\/system$/u);
  await page.keyboard.press("End");
  await expect(tab("Local tuning")).toBeFocused();
  await page.keyboard.press("ArrowRight");
  await expect(tab("Retrieval")).toBeFocused();
  await page.keyboard.press("ArrowLeft");
  await expect(tab("Local tuning")).toBeFocused();
  await page.keyboard.press("Home");
  await page.keyboard.press("ArrowRight");
  const ring = await tab("Routing").evaluate(
    (el) => getComputedStyle(el).boxShadow,
  );
  expect(ring, "focus ring").not.toBe("none");
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\?tab=routing$/u);
  await expect(tab("Routing")).toHaveAttribute("tabindex", "0");
  await expect(tab("Retrieval")).toHaveAttribute("tabindex", "-1");
  await tab("Routing").focus();
  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("Space");
  await expect(page).toHaveURL(/\?tab=local$/u);
});

test("an unsaved Models choice asks before switching tabs", async ({
  page,
}) => {
  await page.goto("/settings/models");
  await settle(page);
  // A provider with no model yet: nothing is saved until a model is.
  await page.getByLabel("Planning model: provider").selectOption("groq");

  const dialog = page.getByRole("dialog", { name: "Discard unsaved changes?" });
  await page.getByRole("tab", { name: "Defaults" }).click();
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(dialog).toBeHidden();
  await expect(page).toHaveURL(/\/settings\/models$/u);

  await page.getByRole("tab", { name: "Defaults" }).click();
  await dialog.getByRole("button", { name: "Discard and switch" }).click();
  await expect(page).toHaveURL(/\?tab=defaults$/u);

  // Nothing unsaved: no prompt.
  await page.getByRole("tab", { name: "API keys" }).click();
  await expect(page).toHaveURL(/\?tab=keys$/u);
  await expect(dialog).toBeHidden();
});

test("an unsaved System value asks before switching tabs", async ({ page }) => {
  await page.goto("/settings/system?tab=local");
  await settle(page);
  await page.getByLabel("Ollama URL").fill("http://gpu-box:11434");
  await page.getByRole("tab", { name: "Routing" }).click();
  const dialog = page.getByRole("dialog", { name: "Discard unsaved changes?" });
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: "Discard and switch" }).click();
  await expect(page).toHaveURL(/\?tab=routing$/u);
});
