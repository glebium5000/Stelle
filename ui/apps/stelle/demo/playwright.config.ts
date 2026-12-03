import { defineConfig } from "@playwright/test";

/**
 * Records the release demo: `pnpm -C ui/apps/stelle exec playwright test -c demo` after
 * `pnpm -C ui build`, with ffmpeg on PATH. Writes the video, its captions and the README
 * screenshot into docs/. Not part of the E2E suite.
 */
export default defineConfig({
  testDir: ".",
  workers: 1,
  timeout: 600_000,
  expect: { timeout: 30_000 },
  reporter: "list",
  use: {
    browserName: "chromium",
    viewport: { width: 1440, height: 900 },
    video: { mode: "on", size: { width: 1440, height: 900 } },
    trace: "off",
    launchOptions: process.env.PW_CHROMIUM_PATH
      ? { executablePath: process.env.PW_CHROMIUM_PATH }
      : {},
  },
});
