import { defineConfig, devices } from "@playwright/test";

/**
 * End-to-end tests against a real `stelle serve`. Run with `pnpm -C ui e2e` after
 * `pnpm -C ui build`. The manual E2E workflow runs them; ci.yml doesn't.
 *
 * STELLE_E2E_ROWS sets the transactions fixture size (50,000 by default).
 * PW_CHROMIUM_PATH points at a Chromium build other than Playwright's own.
 * Every spec runs in Chromium and Firefox. Pick one with `--project chromium`.
 */
export default defineConfig({
  testDir: "e2e",
  fullyParallel: false,
  workers: 1,
  timeout: 120_000,
  expect: { timeout: 15_000 },
  reporter: "list",
  use: {
    viewport: { width: 1440, height: 900 },
    trace: "off",
  },
  projects: [
    {
      name: "chromium",
      use: {
        ...devices["Desktop Chrome"],
        viewport: { width: 1440, height: 900 },
        launchOptions: process.env.PW_CHROMIUM_PATH
          ? { executablePath: process.env.PW_CHROMIUM_PATH }
          : {},
      },
    },
    {
      name: "firefox",
      use: { ...devices["Desktop Firefox"], viewport: { width: 1440, height: 900 } },
    },
  ],
});
