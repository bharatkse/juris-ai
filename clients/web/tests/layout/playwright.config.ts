import { fileURLToPath } from "node:url";

import { defineConfig } from "@playwright/test";

import type { LayoutOptions } from "./fixtures";

/**
 * Layout suite: every route at 1440/1024/390 in light and dark against a
 * production build (`next start`). Run it with `make web-layout-test`, which
 * builds first and runs this inside the Playwright Docker image so the
 * screenshot baselines are byte-stable.
 */
const packageRoot = fileURLToPath(new URL("../..", import.meta.url));
const port = Number(process.env.LAYOUT_PORT ?? 3140);
const baseURL = `http://127.0.0.1:${port}`;

const VIEWPORTS = {
  "1440": { width: 1440, height: 900 },
  "1024": { width: 1024, height: 768 },
  "390": { width: 390, height: 844 },
} as const;

export default defineConfig<LayoutOptions>({
  testDir: ".",
  testMatch: "*.spec.ts",
  fullyParallel: true,
  forbidOnly: Boolean(process.env.CI),
  retries: 0,
  workers: process.env.LAYOUT_WORKERS ?? 4,
  reporter: [
    ["list"],
    ["html", { outputFolder: "../../playwright-report/layout", open: "never" }],
  ],
  outputDir: "../../test-results/layout",
  snapshotPathTemplate: "{testDir}/__screenshots__/{projectName}/{arg}{ext}",
  expect: {
    toHaveScreenshot: { animations: "disabled", caret: "hide", scale: "css" },
  },
  use: {
    baseURL,
    locale: "en-US",
    timezoneId: "UTC",
    reducedMotion: "reduce",
    trace: "retain-on-failure",
  },
  projects: Object.entries(VIEWPORTS).flatMap(([name, viewport]) =>
    (["light", "dark"] as const).map((theme) => ({
      name: `${name}-${theme}`,
      use: { viewport, theme },
    })),
  ),
  webServer: {
    command: `npx next start --hostname 127.0.0.1 --port ${port}`,
    cwd: packageRoot,
    url: `${baseURL}/login`,
    reuseExistingServer: false,
    timeout: 60_000,
  },
});
