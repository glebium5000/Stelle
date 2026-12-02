import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { expect, type Page, test } from "@playwright/test";
import { type Server, startServer } from "./server";

const ROWS = Number(process.env.STELLE_E2E_ROWS ?? 50_000);

let server: Server;
let page: Page;

test.describe.configure({ mode: "serial" });

test.beforeAll(async ({ browser }) => {
  server = await startServer(ROWS);
  page = await browser.newPage();
  await page.goto(server.link());
  const added = await action("data_import_file", {
    path: "data/transactions.parquet",
    mode: "import",
  });
  expect(added.status).toBe("ok");
  await page.reload();
});

test.afterAll(async () => {
  await page?.close();
  server?.stop();
});

/** Call an action as the signed-in browser. */
async function action(name: string, args: object) {
  const response = await page.request.post(new URL(`/api/actions/${name}`, page.url()).href, {
    data: args,
  });
  return response.json();
}

/** Call an action as an MCP client would: the MCP token over HTTP, from outside the browser. */
async function mcp(name: string, args: object) {
  const { port, mcp_token } = JSON.parse(
    readFileSync(join(server.workspace, ".stelle", "server.json"), "utf8"),
  );
  const response = await fetch(`http://127.0.0.1:${port}/api/actions/${name}`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${mcp_token}`,
      "X-Stelle-Client": "e2e-agent",
      "Content-Type": "application/json",
    },
    body: JSON.stringify(args),
  });
  return response.json();
}

async function auditEntries(): Promise<{ tool: string; actor: string; approval: unknown }[]> {
  const response = await page.request.get(new URL("/api/audit/entries?limit=500", page.url()).href);
  return (await response.json()).entries;
}

test("profiling transactions shows the burst week and the round amounts", async () => {
  await page.getByRole("treeitem", { name: /transactions/ }).hover();
  await page.getByRole("button", { name: "Profile transactions" }).click();
  const ts = page.getByTestId("profile-column-ts");
  await expect(ts).toBeVisible();
  // The busiest bin of the ts histogram covers the burst week of 2 to 9 March.
  const busiest = await ts.locator("rect.fill-accent title").textContent();
  const [, from, to] = /^(\d{4}-\d{2}-\d{2}).* to (\d{4}-\d{2}-\d{2})/.exec(busiest ?? "") ?? [];
  expect(from && from <= "2026-03-02").toBe(true);
  expect(to && to >= "2026-03-08").toBe(true);

  const amount = page.getByTestId("profile-column-amount");
  await amount.getByRole("button", { name: "Top values" }).click();
  const top = amount.getByRole("list", { name: "Top values of amount" }).getByRole("listitem");
  const values = await top.evaluateAll((items) =>
    items.slice(0, 3).map((li) => li.children[1]?.textContent),
  );
  expect(values.sort()).toEqual(["1,000", "100", "500"]);
});

test("explain highlights the right text for every item", async () => {
  const sql = [
    "-- Spend by country 📊",
    "WITH big AS (",
    "  SELECT customer_id, sum(amount) AS spent",
    "  FROM transactions",
    "  GROUP BY customer_id",
    ")",
    "SELECT t.country, count(*) AS n, sum(b.spent) AS total",
    "FROM transactions t",
    "JOIN big b ON b.customer_id = t.customer_id",
    "LEFT JOIN transactions p ON p.customer_id = t.counterparty_id",
    "WHERE t.amount > 100",
    "GROUP BY t.country",
  ].join("\n");
  const editor = page.locator(".cm-content");
  await editor.click();
  await page.keyboard.press("ControlOrMeta+a");
  await page.keyboard.press("Delete");
  await page.keyboard.insertText(sql);
  await page.keyboard.press("ControlOrMeta+Shift+E");

  const panel = page.getByTestId("explain-panel");
  await expect(panel.getByRole("button", { name: /^left join/ })).toBeVisible();
  const items = panel.locator("button[data-start]");
  const count = await items.count();
  expect(count).toBeGreaterThan(10);
  const points = [...sql];
  for (let i = 0; i < count; i++) {
    const item = items.nth(i);
    await item.scrollIntoViewIfNeeded();
    await item.hover();
    const start = Number(await item.getAttribute("data-start"));
    const end = Number(await item.getAttribute("data-end"));
    const want = points.slice(start, end).join("");
    await expect
      .poll(async () => (await page.locator(".cm-highlight-range").allTextContents()).join("\n"))
      .toBe(want);
  }

  await panel.getByRole("button", { name: /^left join/ }).click();
  const selected = await page.evaluate(() => window.getSelection()?.toString());
  expect(selected).toBe("LEFT JOIN transactions p ON p.customer_id = t.counterparty_id");
});

test("an MCP request appears in Approvals within 5 seconds, and approving runs it", async () => {
  await page.getByRole("button", { name: /^Approvals/ }).click();
  await expect(page.getByRole("heading", { name: "Approvals" })).toBeVisible();
  const sent = Date.now();
  const asked = await mcp("data_create_table", {
    name: "big_spenders",
    sql: "SELECT customer_id, sum(amount) AS spent FROM transactions GROUP BY 1 HAVING spent > 5000",
  });
  expect(asked.status).toBe("pending");
  const item = page.getByRole("listitem", { name: /Create table big_spenders/ });
  await expect(item).toBeVisible({ timeout: 5000 });
  expect(Date.now() - sent).toBeLessThan(5000);
  await expect(page.getByText(/e2e-agent asks to: Create table big_spenders/)).toBeVisible();

  await item.getByRole("button", { name: "Approve" }).click();
  await expect(item).toContainText("Approved by ui");
  await expect(item.getByRole("figure", { name: /^Result of/ })).toContainText('"row_count"');
  const status = await mcp("approval_status", { approval_id: asked.approval_id });
  expect(status.output.status).toBe("approved");
  const sources = await action("data_list_sources", {});
  expect(sources.output.sources.map((s: { name: string }) => s.name)).toContain("big_spenders");
});

test("rejecting a request records it and runs nothing", async () => {
  const asked = await mcp("data_create_table", { name: "never_made", sql: "SELECT 1 AS x" });
  const item = page.getByRole("listitem", { name: /Create table never_made/ });
  await item.getByRole("button", { name: "Reject" }).click();
  await expect(item).toContainText("Nothing ran");
  const sources = await action("data_list_sources", {});
  expect(sources.output.sources.map((s: { name: string }) => s.name)).not.toContain("never_made");
  const rejected = (await auditEntries()).find(
    (e) =>
      typeof e.approval === "object" &&
      (e.approval as { id?: string; decision?: string }).id === asked.approval_id &&
      (e.approval as { decision?: string }).decision === "rejected",
  );
  expect(rejected?.actor).toBe("ui");
});

test("allowing write lets the next MCP write through and logs the grant; destructive can't be allowed", async () => {
  await expect(page.getByRole("switch")).toHaveCount(2);
  await expect(page.getByRole("switch", { name: /Destructive/ })).toHaveCount(0);
  const write = page.getByRole("switch", { name: "Write" });
  await write.click();
  await expect(write).toHaveAttribute("aria-checked", "true");

  const ran = await mcp("data_create_table", { name: "allowed_table", sql: "SELECT 1 AS x" });
  expect(ran.status).toBe("ok");
  const destructive = await mcp("data_remove_source", { name: "allowed_table" });
  expect(destructive.status).toBe("pending");

  const entries = await auditEntries();
  expect(entries.some((e) => e.tool === "session_allow" && e.actor === "ui")).toBe(true);
  const allowed = entries.find(
    (e) => e.tool === "data_create_table" && e.actor === "mcp:e2e-agent",
  );
  expect(allowed?.approval).toEqual({ decision: "allowed_for_session" });

  await write.click();
  await expect(write).toHaveAttribute("aria-checked", "false");
});

test("verify chain reports intact, then names the line a test edits", async () => {
  await page.getByRole("button", { name: "Audit log" }).click();
  await expect(page.getByRole("table", { name: "Audit entries" })).toBeVisible();
  await page.getByRole("button", { name: "Verify chain" }).click();
  await expect(page.getByTestId("verify-result")).toHaveText(/^Chain intact, \d+ entries$/);

  const log = join(server.workspace, ".stelle", "audit", "audit.jsonl");
  const lines = readFileSync(log, "utf8").split("\n");
  lines[1] = (lines[1] ?? "").replace('"actor":"', '"actor":"x');
  writeFileSync(log, lines.join("\n"));
  await page.getByRole("button", { name: "Verify chain" }).click();
  await expect(page.getByTestId("verify-result")).toHaveText(
    "Line 2 is broken: the entry was changed after it was written.",
  );
});
