import { expect, settle, test } from "./fixtures";
import { ROUTES } from "./routes";

/**
 * Screenshot baselines. Generated and compared only inside the Playwright
 * Docker image (`make web-layout-test` / `make web-layout-update`): font
 * rendering differs between hosts.
 *
 * Light at 1440 and 390 for every route; dark at the same sizes for the routes
 * marked `dark`.
 */
test.skip(!process.env.LAYOUT_VISUAL, "visual baselines run in the Playwright Docker image");

for (const route of ROUTES) {
  test(`${route.name} (${route.path}) matches its baseline`, async ({ page, signIn, theme }) => {
    const width = page.viewportSize()?.width ?? 0;
    test.skip(width === 1024, "baselines at 1440 and 390 only");
    test.skip(theme === "dark" && !route.dark, "dark baselines for the main routes only");

    if (!route.public) await signIn();
    await page.goto(route.path);
    await settle(page);
    await expect(page).toHaveScreenshot(`${route.name}.png`, { fullPage: true });
  });
}
