import { expect, type Page, test } from "@playwright/test";
import { jsHeapBytes } from "./memory";
import { type Server, startServer } from "./server";

/**
 * The brief's scroll check: a 5,000,000-row result scrolled to the end in the browser
 * keeps at most three pages and stays under 500 MB of JS heap. The heap is read in
 * Chromium only; Firefox checks the pages. Runs in the manual E2E workflow.
 */
const ROWS = 5_000_000;
const fmt = (n: number) => new Intl.NumberFormat("en-GB").format(n);

let server: Server;
let page: Page;

test.describe.configure({ mode: "serial", timeout: 600_000 });

test.beforeAll(async ({ browser }) => {
  test.setTimeout(600_000);
  server = await startServer(ROWS);
  page = await browser.newPage();
  await page.goto(server.link());
  const imported = await page.request.post(
    new URL("/api/actions/data_import_file", page.url()).href,
    { data: { path: "data/transactions.parquet", mode: "link" } },
  );
  expect(imported.ok(), await imported.text()).toBe(true);
  await page.reload();
});

test.afterAll(async () => {
  await page?.close();
  server?.stop();
});

test("scrolls 5,000,000 rows to the end with at most three pages and under 500 MB", async ({
  browserName,
}) => {
  const editor = page.locator(".cm-content");
  await editor.click();
  await page.keyboard.insertText("SELECT * FROM transactions");
  await page.keyboard.press("ControlOrMeta+Enter");
  await expect(page.getByTestId("result-status")).toContainText(`${fmt(ROWS)} rows`, {
    timeout: 120_000,
  });

  const grid = page.getByRole("grid");
  const pagesInMemory = page.getByTestId("pages-in-memory");
  let most = 0;
  const steps = 50;
  for (let step = 1; step <= steps; step++) {
    await grid.evaluate((el, f) => {
      el.scrollTop = (el.scrollHeight - el.clientHeight) * f;
    }, step / steps);
    await page.waitForTimeout(150);
    most = Math.max(most, Number(await pagesInMemory.textContent()));
  }
  // Then row by row near the end, the way a person scrolls.
  for (let i = 0; i < 20; i++) {
    await grid.hover();
    await page.mouse.wheel(0, 600);
    await page.waitForTimeout(50);
    most = Math.max(most, Number(await pagesInMemory.textContent()));
  }
  expect(most).toBeLessThanOrEqual(3);
  await expect(grid.getByRole("rowheader").last()).toHaveText(String(ROWS));

  const heap = await jsHeapBytes(page, browserName);
  console.log(
    `${browserName}: at most ${most} pages held; JS heap after scrolling ${fmt(ROWS)} rows: ` +
      (heap === null ? "not measurable here" : `${(heap / 2 ** 20).toFixed(0)} MB`),
  );
  if (heap !== null) expect(heap).toBeLessThan(500 * 2 ** 20);
});
