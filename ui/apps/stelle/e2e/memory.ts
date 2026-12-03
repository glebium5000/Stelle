import type { Page } from "@playwright/test";

/**
 * The page's used JS heap in bytes, through the Chrome DevTools Protocol. Firefox has
 * no equivalent Playwright can read, so it gets null and the caller skips the check.
 */
export async function jsHeapBytes(page: Page, browserName: string): Promise<number | null> {
  if (browserName !== "chromium") return null;
  const cdp = await page.context().newCDPSession(page);
  try {
    await cdp.send("HeapProfiler.collectGarbage");
    await cdp.send("Performance.enable");
    const { metrics } = await cdp.send("Performance.getMetrics");
    return metrics.find((m) => m.name === "JSHeapUsedSize")?.value ?? 0;
  } finally {
    await cdp.detach();
  }
}
