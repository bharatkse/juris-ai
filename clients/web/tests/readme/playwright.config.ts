import { fileURLToPath } from "node:url";

import { defineConfig } from "@playwright/test";

import type { LayoutOptions } from "../layout/fixtures";

/**
 * README screenshots: a few pages at 1440×900 against a production build,
 * with the layout suite's mocked backend and the fictional data in `data.ts`.
 * Run with `make readme-screenshots` (Playwright Docker image, then
 * `optimise.mjs` writes `docs/images/readme/`).
 */
const packageRoot = fileURLToPath(new URL("../..", import.meta.url));
const port = Number(process.env.README_PORT ?? 3141);
const baseURL = `http://127.0.0.1:${port}`;

export default defineConfig<LayoutOptions>({
  testDir: ".",
  testMatch: "capture.spec.ts",
  forbidOnly: Boolean(process.env.CI),
  retries: 0,
  workers: 1,
  reporter: [["list"]],
  outputDir: "../../test-results/readme",
  use: {
    baseURL,
    viewport: { width: 1440, height: 900 },
    locale: "en-US",
    timezoneId: "UTC",
    reducedMotion: "reduce",
  },
  webServer: {
    command: `npx next start --hostname 127.0.0.1 --port ${port}`,
    cwd: packageRoot,
    url: `${baseURL}/login`,
    reuseExistingServer: false,
    timeout: 60_000,
  },
});
