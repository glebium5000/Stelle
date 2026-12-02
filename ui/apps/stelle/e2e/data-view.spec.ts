import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, type Page, test } from "@playwright/test";
import { type Server, startServer } from "./server";

const ROWS = Number(process.env.STELLE_E2E_ROWS ?? 50_000);
const fmt = (n: number) => new Intl.NumberFormat("en-GB").format(n);

let server: Server;
let page: Page;

test.describe.configure({ mode: "serial" });

test.beforeAll(async ({ browser }) => {
  server = await startServer(ROWS);
  page = await browser.newPage();
  await page.goto(server.link());
});

test.afterAll(async () => {
  await page?.close();
  server?.stop();
});

async function runSql(sql: string) {
  const editor = page.locator(".cm-content");
  await editor.click();
  await page.keyboard.press("ControlOrMeta+a");
  await page.keyboard.press("Delete");
  await page.keyboard.insertText(sql);
  await page.keyboard.press("ControlOrMeta+Enter");
}

const status = () => page.getByTestId("result-status");

/** The text of a column's cells in the rows on screen, top to bottom. */
async function visibleColumn(index: number): Promise<string[]> {
  return page
    .getByRole("grid")
    .getByRole("row")
    .evaluateAll(
      (rows, i) =>
        rows
          .filter((r) => r.querySelector('[role="gridcell"]'))
          .sort(
            (a, b) =>
              new DOMMatrix(getComputedStyle(a).transform).m42 -
              new DOMMatrix(getComputedStyle(b).transform).m42,
          )
          .map((r) => r.querySelectorAll('[role="gridcell"]')[i]?.textContent ?? ""),
      index,
    );
}

/** Run SQL through the API, as the signed-in browser, for expected values. */
async function scalar(sql: string): Promise<unknown> {
  const response = await page.request.post(new URL("/api/actions/data_query", page.url()).href, {
    data: { sql, limit: 1 },
  });
  const body = await response.json();
  return body.output.page.rows[0][0];
}

test("opens signed in, with the Data view", async () => {
  await expect(page.getByRole("navigation", { name: "Tools" })).toBeVisible();
  await expect(page.getByText("No sources yet.")).toBeVisible();
  await expect(page).toHaveURL(/127\.0\.0\.1:7380\/(data)?$/);
});

test("adds the transactions file as a source", async () => {
  await page.getByRole("button", { name: "Add source" }).first().click();
  await page.getByRole("option", { name: /data\/transactions\.parquet/ }).click();
  await expect(page.getByLabel("Source name")).toHaveValue("transactions");
  await page.getByRole("button", { name: "Add source", exact: true }).last().click();
  const item = page.getByRole("treeitem", { name: /transactions/ });
  await expect(item).toBeVisible();
  await expect(item).toContainText(fmt(ROWS));
  await item.click();
  await expect(page.getByRole("treeitem", { name: /amount/ })).toBeVisible();
});

test("autocompletes the table's columns", async () => {
  const editor = page.locator(".cm-content");
  await editor.click();
  const rest = " FROM transactions";
  await page.keyboard.insertText(`SELECT am${rest}`);
  for (let i = 0; i < rest.length; i++) await page.keyboard.press("ArrowLeft");
  await page.keyboard.press("Control+Space");
  const list = page.locator(".cm-tooltip-autocomplete");
  await expect(list).toContainText("amount");
  // CodeMirror ignores Enter for 75 ms after the list opens.
  await page.waitForTimeout(150);
  await page.keyboard.press("Enter");
  await expect(editor).toHaveText(/SELECT amount FROM transactions/);
});

test("runs a group-by and shows its rows", async () => {
  await runSql(
    "SELECT country, count(*) AS n, sum(amount) AS total FROM transactions GROUP BY country ORDER BY n DESC",
  );
  await expect(status()).toContainText(/\d+ rows in/);
  const n = Number(await scalar("SELECT count(DISTINCT country) FROM transactions"));
  await expect(status()).toContainText(`${fmt(n)} rows`);
  // Rows show once their Arrow page has arrived.
  await expect
    .poll(async () => (await visibleColumn(0)).filter((c) => /^[A-Z]{2}$/.test(c)).length)
    .toBe(n);
});

test("scrolls the whole result keeping at most three pages", async () => {
  await runSql("SELECT * FROM transactions");
  await expect(status()).toContainText(`${fmt(ROWS)} rows`);
  const grid = page.getByRole("grid");
  const pagesInMemory = page.getByTestId("pages-in-memory");
  let most = 0;
  for (let step = 1; step <= 20; step++) {
    await grid.evaluate((el, f) => {
      el.scrollTop = (el.scrollHeight - el.clientHeight) * f;
    }, step / 20);
    await page.waitForTimeout(120);
    most = Math.max(most, Number(await pagesInMemory.textContent()));
  }
  expect(most).toBeLessThanOrEqual(3);
  await expect(grid.getByRole("rowheader", { name: fmt(ROWS).replaceAll(",", "") })).toBeVisible();
  await expect(grid.getByRole("rowheader").last()).toHaveText(String(ROWS));
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Performance.enable");
  const { metrics } = await cdp.send("Performance.getMetrics");
  const heap = metrics.find((m) => m.name === "JSHeapUsedSize")?.value ?? 0;
  console.log(`JS heap after scrolling ${fmt(ROWS)} rows: ${(heap / 2 ** 20).toFixed(0)} MB`);
  expect(heap).toBeLessThan(500 * 2 ** 20);
});

test("sorting by a column sorts the whole result", async () => {
  const max = String(await scalar("SELECT max(amount) FROM transactions"));
  const min = String(await scalar("SELECT min(amount) FROM transactions"));
  const amountColumn = 7;
  const header = page.getByRole("columnheader", { name: /amount/ });
  await header.getByRole("button").click();
  await expect(header).toHaveAttribute("aria-sort", "ascending");
  await expect(status()).toContainText("sorted");
  expect(Number((await visibleColumn(amountColumn))[0])).toBe(Number(min));

  await header.getByRole("button").click();
  await expect(header).toHaveAttribute("aria-sort", "descending");
  await expect(status()).toContainText(`${fmt(ROWS)} rows`);
  expect(Number((await visibleColumn(amountColumn))[0])).toBe(Number(max));

  const grid = page.getByRole("grid");
  await grid.evaluate((el) => {
    el.scrollTop = el.scrollHeight;
  });
  await expect(grid.getByRole("rowheader").last()).toHaveText(String(ROWS));
  await expect.poll(async () => (await visibleColumn(amountColumn)).at(-1)).toMatch(/\d/);
  expect(Number((await visibleColumn(amountColumn)).at(-1))).toBe(Number(min));
});

test("cancel stops a long query and history says cancelled", async () => {
  await runSql("SELECT sum(a.range * b.range) FROM range(200000) a, range(200000) b");
  const cancel = page.getByRole("button", { name: "Cancel" }).last();
  await expect(cancel).toBeVisible();
  await page.waitForTimeout(800);
  const clicked = Date.now();
  await cancel.click();
  await expect(status()).toContainText("Cancelled after");
  expect(Date.now() - clicked).toBeLessThan(1500);

  await page.getByRole("tab", { name: "History" }).click();
  const latest = page.getByRole("list", { name: "Query history" }).getByRole("listitem").first();
  await expect(latest).toContainText("range(200000)");
  await expect(latest).toContainText("cancelled");
  await page.getByRole("tab", { name: "Sources" }).click();
});

test("the database dialog never sends the password in an action call", async () => {
  const password = "e2e-Secret-Pw-4471";
  const actionBodies: string[] = [];
  const secretBodies: string[] = [];
  await page.route("**/api/secrets/**", async (route) => {
    secretBodies.push(route.request().postData() ?? "");
    await route.fulfill({ json: { name: "crm_pw", reference: "secret:crm_pw" } });
  });
  await page.route("**/api/actions/data_attach_database", async (route) => {
    actionBodies.push(route.request().postData() ?? "");
    await route.fulfill({
      status: 400,
      json: { code: "attach_failed", message: "Couldn't connect (test)." },
    });
  });

  await page.getByRole("button", { name: "Add source" }).first().click();
  await page.getByRole("tab", { name: "Database" }).click();
  await page.getByLabel("Name in SQL").fill("crm");
  await page.getByLabel("Database name").fill("crm");
  await page.getByLabel("User").fill("analyst");
  await page.getByLabel("Secret name").fill("crm_pw");
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Attach database" }).click();
  await expect(page.getByText("Couldn't connect (test).")).toBeVisible();

  expect(secretBodies).toEqual([JSON.stringify({ value: password })]);
  expect(actionBodies).toHaveLength(1);
  expect(actionBodies[0]).not.toContain(password);
  expect(JSON.parse(actionBodies[0] ?? "{}").password).toBe("secret:crm_pw");
  await page.keyboard.press("Escape");
  await page.unrouteAll();

  const sources = readFileSync(join(server.workspace, "sources.yaml"), "utf8");
  expect(sources).not.toContain(password);
});
