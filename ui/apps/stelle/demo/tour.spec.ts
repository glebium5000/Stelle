import { execFileSync } from "node:child_process";
import { mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { expect, type Page, test } from "@playwright/test";
import { type Server, startServer } from "../e2e/server";

/**
 * A two to three minute tour for the v0.1.0 release: add a source, query, profile,
 * explain, a notebook with a chart, Claude's request waiting in Approvals and approved
 * through the API, and the audit chain verified.
 */
const ROWS = 1_000_000;
const DOCS = resolve(import.meta.dirname, "../../../../docs");
const VIDEO = join(DOCS, "release", "v0.1.0-demo.webm");
const CAPTIONS = join(DOCS, "release", "v0.1.0-demo.vtt");
const SCREENSHOT = join(DOCS, "screenshots", "readme.png");

let server: Server;
let started = 0;
const cues: { at: number; text: string }[] = [];

/** Start a caption, shown until the next one. */
function caption(text: string) {
  cues.push({ at: Date.now() - started, text });
  console.log(`[${((Date.now() - started) / 1000).toFixed(0)} s] ${text}`);
}

/** Pauses are long enough to read each caption. */
const PACE = 1.5;
const pause = (page: Page, seconds: number) => page.waitForTimeout(seconds * 1000 * PACE);

async function typeSql(page: Page, sql: string) {
  const editor = page.locator(".cm-content").first();
  await editor.focus();
  await page.keyboard.press("ControlOrMeta+a");
  await page.keyboard.press("Delete");
  // insertText keeps the editor from adding its own closing brackets and indents.
  const lines = sql.split("\n");
  for (const [i, line] of lines.entries()) {
    await page.keyboard.insertText(line);
    await page.waitForTimeout(350);
    if (i < lines.length - 1) await page.keyboard.insertText("\n");
  }
  // Close the completion list so it doesn't cover the next click.
  if (await page.locator(".cm-tooltip-autocomplete").isVisible())
    await page.keyboard.press("Escape");
}

function stamp(ms: number): string {
  const total = Math.max(ms, 0);
  const h = Math.floor(total / 3_600_000);
  const m = Math.floor((total % 3_600_000) / 60_000);
  const s = Math.floor((total % 60_000) / 1000);
  const rest = total % 1000;
  const two = (n: number) => String(n).padStart(2, "0");
  return `${two(h)}:${two(m)}:${two(s)}.${String(rest).padStart(3, "0")}`;
}

function writeCaptions(end: number) {
  const blocks = cues.map((cue, i) => {
    const until = cues[i + 1]?.at ?? end;
    return `${i + 1}\n${stamp(cue.at)} --> ${stamp(until)}\n${cue.text}`;
  });
  writeFileSync(CAPTIONS, `WEBVTT\n\n${blocks.join("\n\n")}\n`);
}

test.beforeAll(async () => {
  test.setTimeout(600_000);
  server = await startServer(ROWS);
});

test.afterAll(() => {
  server?.stop();
});

test("tour", async ({ page }) => {
  mkdirSync(join(DOCS, "release"), { recursive: true });
  started = Date.now();

  caption("Stelle runs on your machine. stelle serve opens it in the browser, signed in.");
  await page.goto(server.link());
  await expect(page.getByText("No sources yet.")).toBeVisible();
  await pause(page, 5);

  caption("Add a source: a Parquet file of a million card transactions in the workspace.");
  await page.getByRole("button", { name: "Add source" }).first().click();
  await pause(page, 2);
  await page.getByRole("option", { name: /data\/transactions\.parquet/ }).click();
  await pause(page, 2);
  await page.getByRole("button", { name: "Add source", exact: true }).last().click();
  const source = page.getByRole("treeitem", { name: /transactions/ });
  await expect(source).toContainText("1,000,000");
  await source.click();
  await pause(page, 5);

  caption("Query it in SQL. Ctrl+Enter runs the statement under the cursor.");
  await typeSql(
    page,
    [
      "SELECT country, count(*) AS payments, round(sum(amount), 2) AS total",
      "FROM transactions",
      "GROUP BY country",
      "ORDER BY total DESC",
    ].join("\n"),
  );
  await pause(page, 1);
  await page.keyboard.press("ControlOrMeta+Enter");
  await expect(page.getByTestId("result-status")).toContainText(/rows in/);
  await pause(page, 6);

  caption("Every row of every result can be scrolled. The grid keeps three pages in memory.");
  await typeSql(page, "SELECT * FROM transactions");
  await page.keyboard.press("ControlOrMeta+Enter");
  await expect(page.getByTestId("result-status")).toContainText("1,000,000 rows");
  const grid = page.getByRole("grid");
  for (let step = 1; step <= 10; step++) {
    await grid.evaluate((el, f) => {
      el.scrollTop = (el.scrollHeight - el.clientHeight) * f;
    }, step / 10);
    await pause(page, 0.6);
  }
  await pause(page, 3);

  caption("Profile a table: types, nulls, ranges, histograms, and flags that say why.");
  await source.hover();
  await page.getByRole("button", { name: "Profile transactions" }).click();
  await expect(page.getByTestId("profile-column-ts")).toBeVisible();
  await pause(page, 5);
  const amount = page.getByTestId("profile-column-amount");
  await amount.scrollIntoViewIfNeeded();
  await amount.getByRole("button", { name: "Top values" }).click();
  await pause(page, 6);

  caption("Explain a query: each table, join, filter and column, linked to its SQL.");
  await typeSql(
    page,
    [
      "WITH big AS (",
      "  SELECT customer_id, sum(amount) AS spent",
      "  FROM transactions GROUP BY customer_id",
      ")",
      "SELECT t.country, count(*) AS n, sum(b.spent) AS total",
      "FROM transactions t",
      "JOIN big b ON b.customer_id = t.customer_id",
      "WHERE t.amount > 100",
      "GROUP BY t.country",
    ].join("\n"),
  );
  await page.keyboard.press("ControlOrMeta+Shift+E");
  const panel = page.getByTestId("explain-panel");
  await expect(panel.locator("button[data-start]").first()).toBeVisible();
  const items = panel.locator("button[data-start]");
  const count = Math.min(await items.count(), 8);
  for (let i = 0; i < count; i++) {
    await items.nth(i).scrollIntoViewIfNeeded();
    await items.nth(i).hover();
    await pause(page, 1.2);
  }
  await pause(page, 2);

  caption("Notebooks are Markdown files with SQL, Python and chart cells.");
  await page.getByRole("button", { name: "Notebooks" }).click();
  await page
    .getByRole("list", { name: "Notebooks" })
    .getByRole("button", { name: "demo", exact: true })
    .click();
  await expect(page.getByRole("heading", { name: "Card payments", level: 1 })).toBeVisible();
  await pause(page, 4);

  caption("Run all runs each cell in order. Changing a SQL cell reruns the cells that read it.");
  await page.getByRole("button", { name: /Run all/ }).click();
  const chart = page.getByTestId("cell-monthly_chart");
  await expect(chart.getByTestId("cell-state")).toHaveText("Fresh", { timeout: 120_000 });
  await page.getByTestId("cell-top_share").scrollIntoViewIfNeeded();
  await pause(page, 4);
  await chart.scrollIntoViewIfNeeded();
  await expect(chart.locator("g.mark-rect path")).toHaveCount(12);
  await pause(page, 6);

  caption("Claude Code asks through stelle mcp. A write waits in Approvals until you decide.");
  await page.getByRole("button", { name: /^Approvals/ }).click();
  await expect(page.getByRole("heading", { name: "Approvals" })).toBeVisible();
  const { port, mcp_token } = JSON.parse(
    readFileSync(join(server.workspace, ".stelle", "server.json"), "utf8"),
  );
  const asked = await fetch(`http://127.0.0.1:${port}/api/actions/data_create_table`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${mcp_token}`,
      "X-Stelle-Client": "claude-code",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      name: "big_spenders",
      sql: "SELECT customer_id, sum(amount) AS spent FROM transactions GROUP BY 1 HAVING spent > 5000",
    }),
  }).then((r) => r.json());
  expect(asked.status).toBe("pending");
  const item = page.getByRole("listitem", { name: /Create table big_spenders/ });
  await expect(item).toBeVisible();
  await pause(page, 7);

  caption("Approve it here, with stelle approvals approve, or through the API with the CLI token.");
  const { cli_token } = JSON.parse(
    readFileSync(join(server.workspace, ".stelle", "cli.json"), "utf8"),
  );
  const approved = await fetch(
    `http://127.0.0.1:${port}/api/approvals/${asked.approval_id}/approve`,
    { method: "POST", headers: { Authorization: `Bearer ${cli_token}` } },
  ).then((r) => r.json());
  expect(approved.status).toBe("approved");
  await expect(item).toContainText("Approved by cli", { timeout: 15_000 });
  await pause(page, 7);

  caption("Every MCP call is in the audit log. Verify checks the hash chain from end to end.");
  await page.getByRole("button", { name: "Audit log" }).click();
  await expect(page.getByRole("table", { name: "Audit entries" })).toBeVisible();
  await pause(page, 4);
  await page.getByRole("button", { name: "Verify chain" }).click();
  await expect(page.getByTestId("verify-result")).toHaveText(/^Chain intact/);
  await pause(page, 6);

  const end = Date.now() - started;
  writeCaptions(end);
  console.log(`Tour length: ${(end / 1000).toFixed(0)} s`);
  await page.close();
  // Playwright records at a high bitrate. Re-encode so the file stays small enough
  // to keep in the repository (ffmpeg has to be on PATH).
  const raw = test.info().outputPath("raw.webm");
  await page.video()?.saveAs(raw);
  execFileSync("ffmpeg", [
    ...["-loglevel", "error", "-y", "-i", raw, "-an"],
    ...["-c:v", "libvpx-vp9", "-crf", "42", "-b:v", "0", "-row-mt", "1"],
    ...["-deadline", "good", "-cpu-used", "4", VIDEO],
  ]);
  rmSync(raw);
});

test("README screenshot", async ({ browser }) => {
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    deviceScaleFactor: 2,
    recordVideo: undefined,
  });
  const page = await context.newPage();
  await page.goto(server.link());
  await page.emulateMedia({ colorScheme: "light" });
  await typeSql(
    page,
    [
      "SELECT country, count(*) AS payments, round(sum(amount), 2) AS total",
      "FROM transactions",
      "GROUP BY country",
      "ORDER BY total DESC",
    ].join("\n"),
  );
  await page.keyboard.press("ControlOrMeta+Enter");
  await expect(page.getByTestId("result-status")).toContainText(/rows in/);
  const source = page.getByRole("treeitem", { name: /^transactions/ });
  await source.hover();
  await page.getByRole("button", { name: "Profile transactions" }).click();
  await expect(page.getByTestId("profile-column-ts")).toBeVisible();
  await page.mouse.move(700, 450);
  await expect(page.locator("[data-sonner-toast]")).toHaveCount(0, { timeout: 15_000 });
  await page.screenshot({ path: SCREENSHOT });
  await context.close();
});
