import type { Page } from "@playwright/test";

import { expect, settle, test } from "./fixtures";
import { conversations, localStores } from "./data";

const chat = conversations[2]!.title;
const doc = localStores.documents[0]!.name;
const mobile = (page: Page) => (page.viewportSize()?.width ?? 0) < 768;

async function openSidebar(page: Page) {
  if (mobile(page)) await page.getByRole("button", { name: "Open sidebar" }).click();
}

async function rowAction(page: Page, label: string, item: string) {
  await page.getByRole("button", { name: `Actions for ${label}` }).first().click();
  await page.getByRole("menuitem", { name: item }).click();
}

const DIALOGS: Array<{ name: string; path: string; open: (page: Page) => Promise<void> }> = [
  {
    name: "new project",
    path: "/projects",
    open: (page) => page.getByRole("main").getByRole("button", { name: "New project" }).click(),
  },
  { name: "search", path: "/app", open: (page) => page.keyboard.press("Control+k") },
  { name: "shortcuts", path: "/app", open: (page) => page.keyboard.press("?") },
  {
    name: "rename chat",
    path: "/app",
    open: async (page) => {
      await openSidebar(page);
      await rowAction(page, chat, "Rename");
    },
  },
  {
    name: "move chat",
    path: "/app",
    open: async (page) => {
      await openSidebar(page);
      await rowAction(page, chat, "Move to project");
    },
  },
  {
    name: "delete chat",
    path: "/app",
    open: async (page) => {
      await openSidebar(page);
      await rowAction(page, chat, "Delete");
    },
  },
  { name: "rename document", path: "/library", open: (page) => rowAction(page, doc, "Rename") },
  {
    name: "add document to project",
    path: "/library",
    open: (page) => rowAction(page, doc, "Add to project"),
  },
  { name: "delete document", path: "/library", open: (page) => rowAction(page, doc, "Delete") },
];

for (const dialog of DIALOGS) {
  test(`${dialog.name} dialog fits, is labelled and closes on Esc`, async ({ page, signIn }) => {
    await signIn();
    await page.goto(dialog.path);
    await settle(page);
    await dialog.open(page);

    const element = page.getByRole("dialog");
    await expect(element).toBeVisible();
    await expect(element).toHaveCount(1);

    const labelledBy = await element.getAttribute("aria-labelledby");
    expect(labelledBy, "aria-labelledby").toBeTruthy();
    await expect
      .poll(
        () =>
          page.evaluate(
            (ids) =>
              ids
                .split(/\s+/u)
                .map((id) => document.getElementById(id)?.textContent?.trim() ?? "")
                .join(" ")
                .trim(),
            labelledBy!,
          ),
        { message: "title the dialog is labelled by" },
      )
      .not.toBe("");

    const box = await element.boundingBox();
    const viewport = page.viewportSize()!;
    expect(box!.x).toBeGreaterThanOrEqual(0);
    expect(box!.y).toBeGreaterThanOrEqual(0);
    expect(box!.x + box!.width).toBeLessThanOrEqual(viewport.width + 0.5);
    expect(box!.y + box!.height).toBeLessThanOrEqual(viewport.height + 0.5);

    await page.keyboard.press("Escape");
    await expect(element).toBeHidden();
  });
}
