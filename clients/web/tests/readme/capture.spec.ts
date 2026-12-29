import { fileURLToPath } from "node:url";

import type { Page } from "@playwright/test";

import { expect, settle, test } from "../layout/fixtures";
import { readmeDataset } from "./data";

/**
 * Raw captures, inside the config's outputDir so Playwright clears them at the
 * start of each run; `optimise.mjs` turns them into docs/images/readme/.
 */
const SHOTS = fileURLToPath(new URL("../../test-results/readme/shots/", import.meta.url));

test.use({ dataset: readmeDataset });

async function open(page: Page, signIn: () => Promise<void>, path: string) {
  await signIn();
  await page.goto(path);
  await settle(page);
}

async function shoot(page: Page, name: string) {
  await page.mouse.move(0, 0);
  await page.screenshot({ path: `${SHOTS}${name}.png`, animations: "disabled", caret: "hide" });
}

test.describe("light", () => {
  test.use({ theme: "light" });

  test("home", async ({ page, signIn }) => {
    await open(page, signIn, "/app");
    await shoot(page, "home");
  });

  test("answer with citations", async ({ page, signIn }) => {
    await open(page, signIn, "/app/c/c1");
    await page.getByRole("button", { name: /^Open citation 1:/u }).click();
    await expect(page.getByRole("list", { name: "Citations" })).toBeVisible();
    await settle(page);
    await shoot(page, "answer-cited");
  });

  test("general information answer", async ({ page, signIn }) => {
    await open(page, signIn, "/app/c/c2");
    await expect(page.getByText("General information", { exact: true })).toBeVisible();
    await shoot(page, "answer-general");
  });

  test("matters", async ({ page, signIn }) => {
    await open(page, signIn, "/matters");
    await shoot(page, "matters");
  });

  test("matter", async ({ page, signIn }) => {
    await open(page, signIn, "/matters/p1");
    await shoot(page, "matter");
  });

  test("library", async ({ page, signIn }) => {
    await open(page, signIn, "/library");
    await shoot(page, "library");
  });

  test("memory settings", async ({ page, signIn }) => {
    await open(page, signIn, "/settings/memory/mem1");
    await shoot(page, "settings");
  });
});

test.describe("dark", () => {
  test.use({ theme: "dark" });

  test("collapsed sidebar", async ({ page, signIn }) => {
    await page.addInitScript(() => localStorage.setItem("juris-sidebar-collapsed", "1"));
    await open(page, signIn, "/app/c/c1");
    await shoot(page, "sidebar-collapsed-dark");
  });
});
