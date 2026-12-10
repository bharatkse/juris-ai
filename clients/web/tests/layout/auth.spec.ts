import type { Page } from "@playwright/test";

import { expect, settle, test } from "./fixtures";

async function expectQuietLanding(page: Page) {
  await page.waitForURL(/\/app$/u);
  await settle(page);
  // Give a late toast or dialog time to appear before asserting it never does.
  await page.waitForTimeout(1_000);
  await expect(page.locator("[data-sonner-toast]")).toHaveCount(0);
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.getByRole("alertdialog")).toHaveCount(0);
}

test("signing in lands on /app with no dialog or toast", async ({ page, signIn }) => {
  await page.goto("/login");
  await settle(page);
  await page.getByLabel("Email").fill("researcher@example.com");
  await page.getByLabel("Password").fill("correct horse battery");
  // The real login route sets this cookie; the mock cannot.
  await signIn();
  await page.getByRole("button", { name: "Sign in" }).click();
  await expectQuietLanding(page);
});

test("registering lands on /app with no dialog or toast", async ({ page, signIn }) => {
  await page.goto("/register");
  await settle(page);
  await page.getByLabel("Email").fill("new@example.com");
  await page.getByLabel("Password", { exact: true }).fill("correct horse battery");
  await page.getByLabel("Confirm password").fill("correct horse battery");
  await signIn();
  await page.getByRole("button", { name: "Create account" }).click();
  await expectQuietLanding(page);
});
