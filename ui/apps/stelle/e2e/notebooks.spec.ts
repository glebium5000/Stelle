import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { expect, type Locator, type Page, test } from "@playwright/test";
import { type Server, startServer } from "./server";

const ROWS = Number(process.env.STELLE_E2E_ROWS ?? 50_000);
/** Set to a folder to keep screenshots of the notebook and its chart, light and dark. */
const SHOTS = process.env.STELLE_SCREENSHOT_DIR;

let server: Server;
let page: Page;

test.describe.configure({ mode: "serial" });

test.beforeAll(async ({ browser }) => {
  server = await startServer(ROWS);
  page = await browser.newPage({ deviceScaleFactor: SHOTS ? 2 : 1 });
  await page.goto(server.link());
  const added = await action("data_import_file", {
    path: "data/transactions.parquet",
    mode: "link",
  });
  expect(added.status).toBe("ok");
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

type Cell = {
  id: string | null;
  state: string | null;
  output: { finished_at: string; row_count: number | null } | null;
};

async function cells(): Promise<Record<string, Cell>> {
  const read = await action("data_read_notebook", { notebook: "demo" });
  const all: Cell[] = read.output.cells;
  return Object.fromEntries(all.filter((c) => c.id).map((c) => [c.id, c]));
}

const cell = (id: string): Locator => page.getByTestId(`cell-${id}`);
const state = (id: string): Locator => cell(id).getByTestId("cell-state");
const notebookFile = () => join(server.workspace, "notebooks", "demo.md");

async function shot(name: string, target: Locator | Page = page) {
  if (!SHOTS) return;
  mkdirSync(SHOTS, { recursive: true });
  // Wait for "Saved" and the like to leave, so they aren't in the picture.
  await expect(page.locator("[data-sonner-toast]")).toHaveCount(0, { timeout: 15_000 });
  await target.screenshot({ path: join(SHOTS, `${name}.png`) });
}

const SQL_CELLS = [
  "card_payments",
  "monthly_totals",
  "weekly_counts",
  "burst_week",
  "top_customers",
  "planted",
];

test("the demo notebook is in the list and opens", async () => {
  await page.getByRole("button", { name: "Notebooks" }).click();
  await expect(page.getByText("Pick a notebook on the left")).toBeVisible();
  await page
    .getByRole("list", { name: "Notebooks" })
    .getByRole("button", { name: "demo", exact: true })
    .click();
  await expect(page).toHaveURL(/\/notebooks\/demo$/);
  await expect(page.getByRole("heading", { name: "Card payments", level: 1 })).toBeVisible();
  // Prose is rendered Markdown, not its source.
  await expect(page.getByRole("heading", { name: "The burst week" })).toBeVisible();
  for (const id of [...SQL_CELLS, "top_share"]) await expect(state(id)).toHaveText("Stale");
  await expect(cell("monthly_chart")).toContainText("monthly_totals hasn't run yet.");
  // Each cell says what it reads and what reads it.
  await expect(cell("weekly_counts").getByTestId("cell-links")).toHaveText(
    "readscard_paymentsread byburst_week",
  );
});

test("Run all runs the notebook from top to bottom", async () => {
  await page.getByRole("button", { name: /Run all/ }).click();
  for (const id of [...SQL_CELLS, "top_share", "monthly_chart"]) {
    await expect(state(id)).toHaveText("Fresh", { timeout: 60_000 });
  }
  await expect(cell("monthly_totals")).toContainText("12 rows");
  await expect(cell("burst_week").getByRole("grid")).toContainText("2026-03-02");
  await expect(cell("top_customers")).toContainText("10 rows");
  // The Python cell printed a line and returned a DataFrame, shown in the same grid.
  await expect(cell("top_share").getByTestId("cell-text")).toContainText(
    "The top ten customers made",
  );
  await expect(cell("top_share").getByRole("grid")).toContainText("share");
  // The chart drew twelve bars, one per month.
  const chart = cell("monthly_chart").getByRole("img", { name: /^Chart monthly_chart/ });
  await expect(chart.locator("svg")).toBeVisible();
  await expect(chart.locator("g.mark-rect path")).toHaveCount(12);
  // Running wrote nothing to the file.
  expect(readFileSync(notebookFile(), "utf8")).not.toContain("2026-03-02");
  await expect(page.getByText("Unsaved changes")).toHaveCount(0);

  await page.getByTestId("notebook-cells").evaluate((el) => {
    el.scrollTop = 0;
  });
  await shot("notebook-light");
  await cell("monthly_chart").scrollIntoViewIfNeeded();
  await shot("chart-light", cell("monthly_chart"));
});

test("changing the first cell reruns only the cells that read it", async () => {
  const before = await cells();
  const editor = cell("card_payments").locator(".cm-content");
  await editor.click();
  await page.keyboard.press("ControlOrMeta+End");
  await page.keyboard.insertText(" and amount > 50");

  // Typing makes the cell and everything downstream stale. The cell that reads the
  // source itself stays fresh.
  for (const id of SQL_CELLS.slice(0, 5)) await expect(state(id)).toHaveText("Stale");
  await expect(state("top_share")).toHaveText("Stale");
  await expect(state("planted")).toHaveText("Fresh");
  await expect(page.getByRole("status")).toHaveText("Unsaved changes");

  await page.keyboard.press("ControlOrMeta+Enter");
  for (const id of SQL_CELLS.slice(0, 5)) {
    await expect(state(id)).toHaveText("Fresh", { timeout: 60_000 });
  }
  await expect(state("monthly_chart")).toHaveText("Fresh");
  // Python cells wait to be run.
  await expect(state("top_share")).toHaveText("Stale");

  const after = await cells();
  for (const id of SQL_CELLS.slice(0, 5)) {
    expect(after[id]?.output?.finished_at, id).not.toBe(before[id]?.output?.finished_at);
  }
  expect(after.planted?.output?.finished_at).toBe(before.planted?.output?.finished_at);
  expect(after.top_share?.output?.finished_at).toBe(before.top_share?.output?.finished_at);
  expect(after.card_payments?.output?.row_count).toBeLessThan(
    before.card_payments?.output?.row_count ?? 0,
  );

  // Running the Python cell by hand brings it up to date.
  await cell("top_share").getByRole("button", { name: "Run top_share" }).click();
  await expect(state("top_share")).toHaveText("Fresh", { timeout: 60_000 });
});

test("saving writes the file, and only the edited cell's lines change", async () => {
  const original = readFileSync(notebookFile(), "utf8");
  await page.keyboard.press("ControlOrMeta+s");
  await expect(page.getByText("Unsaved changes")).toHaveCount(0);
  const saved = readFileSync(notebookFile(), "utf8");
  expect(saved).toBe(
    original.replace("where channel = 'card'", "where channel = 'card' and amount > 50"),
  );
});

test("a bar chart built with the form is written into the notebook", async () => {
  await cell("top_customers").getByRole("button", { name: "More for top_customers" }).click();
  await page.getByRole("menuitem", { name: "Add a chart of this" }).click();
  const chart = cell("cell_1");
  await expect(chart).toBeVisible();
  await expect(chart.getByRole("combobox", { name: "Cell to draw" })).toHaveText("top_customers");

  const pick = async (label: string, option: string) => {
    await chart.getByRole("combobox", { name: label, exact: true }).click();
    await page.getByRole("option", { name: option, exact: true }).click();
  };
  await pick("Chart", "Bar");
  await pick("X", "customer_id");
  await pick("Y", "total");
  await pick("Aggregation", "Sum");
  await pick("Colour", "payments");
  await pick("Colour", "None");
  const title = chart.getByRole("textbox", { name: "Title" });
  await title.fill("Top ten customers");
  await title.press("Enter");

  const drawn = chart.getByRole("img", { name: "Chart cell_1 of top_customers" });
  await expect(drawn.locator("g.mark-rect path")).toHaveCount(10);
  await expect(drawn).toContainText("Top ten customers");

  // The spec can be read and edited by hand too.
  await chart.getByRole("button", { name: "Spec" }).click();
  await expect(chart.locator(".cm-content")).toContainText('"aggregate": "sum"');

  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Unsaved changes")).toHaveCount(0);
  const text = readFileSync(notebookFile(), "utf8");
  const block = /```vega-lite \{#cell_1 data=top_customers\}\n([\s\S]*?)\n```/.exec(text);
  expect(block).not.toBeNull();
  expect(JSON.parse(block?.[1] ?? "{}")).toEqual({
    title: "Top ten customers",
    mark: "bar",
    encoding: {
      x: { field: "customer_id", type: "quantitative" },
      y: { field: "total", type: "quantitative", aggregate: "sum" },
    },
  });
});

for (const scheme of ["light", "dark"] as const) {
  test(`a chart exports as PNG and SVG in the ${scheme} theme`, async () => {
    await page.emulateMedia({ colorScheme: scheme });
    await expect(page.locator("html")).toHaveAttribute("data-theme", scheme);
    const chart = cell("monthly_chart");
    // The surface colour, as Vega writes it into an exported SVG.
    const surface = scheme === "dark" ? 'fill="#1f2522"' : 'fill="#fff"';
    // The chart is redrawn in the theme's colours.
    const drawn = chart.getByRole("img", { name: /^Chart monthly_chart/ }).locator("svg.marks");
    await expect(drawn).toHaveCSS(
      "background-color",
      scheme === "dark" ? "rgb(31, 37, 34)" : "rgb(255, 255, 255)",
    );

    const save = async (kind: "PNG image" | "SVG image") => {
      await chart.getByRole("button", { name: "Export" }).click();
      const [download] = await Promise.all([
        page.waitForEvent("download"),
        page.getByRole("menuitem", { name: kind }).click(),
      ]);
      return { name: download.suggestedFilename(), bytes: readFileSync(await download.path()) };
    };
    const png = await save("PNG image");
    expect(png.name).toBe("monthly_chart.png");
    expect(png.bytes.subarray(1, 4).toString("latin1")).toBe("PNG");
    expect(png.bytes.byteLength).toBeGreaterThan(5000);

    const svg = await save("SVG image");
    expect(svg.name).toBe("monthly_chart.svg");
    const markup = svg.bytes.toString("utf8");
    expect(markup).toContain("<svg");
    expect(markup).toContain("Card payments by month");
    expect(markup.toLowerCase()).toContain(surface);

    if (scheme === "dark") {
      await shot("chart-dark", chart);
      await page.getByTestId("notebook-cells").evaluate((el) => {
        el.scrollTop = 0;
      });
      await shot("notebook-dark");
    }
  });
}

test("a long Python cell can be cancelled, and the kernel carries on", async () => {
  await page.emulateMedia({ colorScheme: "light" });
  const add = page.getByRole("button", { name: "Python", exact: true });
  await add.last().click();
  const sleeper = cell("cell_2");
  await expect(sleeper).toBeVisible();
  await sleeper.locator(".cm-content").click();
  await page.keyboard.insertText("import time\nkept = 41\ntime.sleep(60)");
  await page.keyboard.press("ControlOrMeta+Enter");
  await expect(sleeper.getByTestId("cell-state")).toHaveText("Running");
  await page.waitForTimeout(1500);

  const started = Date.now();
  await sleeper.getByRole("button", { name: "Cancel" }).click();
  await expect(sleeper).toContainText("Cancelled.", { timeout: 3000 });
  expect(Date.now() - started).toBeLessThan(3000);
  await expect(sleeper.getByTestId("cell-state")).toHaveText("Stale");

  // The variable set before the sleep is still there.
  await sleeper.locator(".cm-content").click();
  await page.keyboard.press("ControlOrMeta+a");
  await page.keyboard.insertText("kept + 1");
  await page.keyboard.press("ControlOrMeta+Enter");
  await expect(sleeper.getByTestId("cell-text")).toHaveText("42", { timeout: 30_000 });

  await sleeper.getByRole("button", { name: "More for cell_2" }).click();
  await page.getByRole("menuitem", { name: "Delete cell" }).click();
  await expect(sleeper).toHaveCount(0);
  // Adding a cell and deleting it again leaves the text as the file has it.
  await expect(page.getByText("Unsaved changes")).toHaveCount(0);
});

test("a cycle is reported on both cells and nothing runs", async () => {
  const a = cell("weekly_counts");
  await a.locator(".cm-content").click();
  await page.keyboard.press("ControlOrMeta+a");
  await page.keyboard.insertText("select * from burst_week");
  for (const id of ["weekly_counts", "burst_week"]) {
    await expect(state(id)).toHaveText("Error");
    await expect(cell(id).getByRole("alert")).toContainText(
      "`weekly_counts` and `burst_week` read from each other",
    );
  }
  const before = await cells();
  await page.getByRole("button", { name: /Run all/ }).click();
  await expect(state("planted")).toHaveText("Fresh", { timeout: 60_000 });
  await expect(page.getByRole("button", { name: /Run all/ })).toBeEnabled();
  const after = await cells();
  expect(after.weekly_counts?.state).toBe("error");
  expect(after.burst_week?.state).toBe("error");
  expect(after.planted?.output?.finished_at).not.toBe(before.planted?.output?.finished_at);
});

test("a change on disk during unsaved edits asks which to keep", async () => {
  // The cycle from the last test is still unsaved. Change the file under it.
  const onDisk = `${readFileSync(notebookFile(), "utf8")}\nAdded in another editor.\n`;
  writeFileSync(notebookFile(), onDisk);
  const banner = page.getByText(/changed on disk while you had unsaved edits/);
  await expect(banner).toBeVisible({ timeout: 10_000 });
  await page.getByRole("button", { name: "Load the file" }).click();
  await expect(banner).toHaveCount(0);
  await expect(page.getByText("Added in another editor.")).toBeVisible();
  await expect(state("weekly_counts")).not.toHaveText("Error");
  await expect(page.getByText("Unsaved changes")).toHaveCount(0);

  // With nothing unsaved, a change on disk is just picked up.
  writeFileSync(notebookFile(), onDisk.replace("Added in another editor.", "Changed again."));
  await expect(page.getByText("Changed again.")).toBeVisible({ timeout: 10_000 });
});

test("Claude can read notebooks, and a proposed cell shows as a diff and is written on approval", async () => {
  const listed = await mcp("data_list_notebooks", {});
  expect(listed.output.notebooks.map((n: { name: string }) => n.name)).toEqual(["demo"]);
  const read = await mcp("data_read_notebook", { notebook: "demo" });
  const monthly = read.output.cells.find((c: Cell) => c.id === "monthly_totals");
  expect(monthly.source).toContain("from card_payments");
  expect(monthly.output.row_count).toBe(12);
  expect(monthly.output.preview).toHaveLength(5);

  const source =
    "select country, count(*) as payments from card_payments group by 1 order by 2 desc";
  const asked = await mcp("data_propose_cell", {
    notebook: "demo",
    cell: "by_country",
    language: "sql",
    source,
    after: "top_customers",
  });
  expect(asked.status).toBe("pending");
  expect(readFileSync(notebookFile(), "utf8")).not.toContain("by_country");

  await page.getByRole("button", { name: /^Approvals/ }).click();
  const item = page.getByRole("listitem", { name: /Add or change SQL cell by_country/ });
  const diff = item.getByRole("figure", { name: /^Change proposed by/ });
  await expect(diff.locator('[data-line="added"]')).toContainText([
    "+```sql {#by_country}",
    `+${source}`,
    "+```",
  ]);
  await expect(diff.locator('[data-line="removed"]')).toHaveCount(0);
  await item.getByRole("button", { name: "Approve" }).click();
  await expect(item).toContainText("Approved by ui");
  expect(readFileSync(notebookFile(), "utf8")).toContain(
    `\`\`\`sql {#by_country}\n${source}\n\`\`\`\n`,
  );
});

test("Claude runs a SQL cell after approval, and a Python run asks even with write allowed", async () => {
  const run = await mcp("data_run_notebook_cell", { notebook: "demo", cell: "by_country" });
  expect(run.status).toBe("pending");
  const item = page.getByRole("listitem", { name: /Run cell by_country/ });
  // The request shows the SQL that would run.
  await expect(item.getByRole("figure", { name: /would run$/ })).toContainText(
    "from card_payments group by 1",
  );
  await item.getByRole("button", { name: "Approve" }).click();
  await expect(item).toContainText("Approved by ui");
  const status = await mcp("approval_status", { approval_id: run.approval_id });
  expect(status.output.result.ran).toEqual(["by_country"]);
  expect(status.output.result.cells[0].state).toBe("fresh");

  const write = page.getByRole("switch", { name: "Write" });
  await write.click();
  await expect(write).toHaveAttribute("aria-checked", "true");
  const allowed = await mcp("data_run_notebook_cell", { notebook: "demo", cell: "by_country" });
  expect(allowed.status).toBe("ok");

  // Python never rides on the allowance: not to run, and not to be written.
  const refused = await mcp("data_run_notebook_cell", { notebook: "demo", cell: "top_share" });
  expect(refused.code).toBe("cell_not_runnable");
  const python = await mcp("data_run_python_cell", { notebook: "demo", cell: "top_share" });
  expect(python.status).toBe("pending");
  const proposed = await mcp("data_propose_python_cell", {
    notebook: "demo",
    cell: "sneaky",
    source: "import os\nos.listdir('.')",
  });
  expect(proposed.status).toBe("pending");
  expect(readFileSync(notebookFile(), "utf8")).not.toContain("sneaky");

  const pythonRun = page.getByRole("listitem", { name: /Run Python cell top_share/ });
  await expect(pythonRun.getByRole("figure", { name: /would run$/ })).toContainText(
    'stelle.cell("top_customers")',
  );
  await expect(pythonRun).toContainText("Approving runs this code as you");
  await pythonRun.getByRole("button", { name: "Approve" }).click();
  await expect(pythonRun).toContainText("Approved by ui", { timeout: 60_000 });
  const done = await mcp("approval_status", { approval_id: python.approval_id });
  expect(done.output.result.cells[0].output.text).toContain("The top ten customers made");

  await write.click();
  await expect(write).toHaveAttribute("aria-checked", "false");
});

test("a notebook can be created, renamed and deleted, with a confirmation", async () => {
  await page.getByRole("button", { name: "Notebooks" }).click();
  await page.getByRole("button", { name: "New notebook" }).click();
  await page.getByRole("textbox", { name: "Name of the new notebook" }).fill("scratch");
  await page.getByRole("button", { name: "Create" }).click();
  await expect(page).toHaveURL(/\/notebooks\/scratch$/);
  await expect(page.getByRole("heading", { name: "scratch", level: 1 }).first()).toBeVisible();

  const list = page.getByRole("list", { name: "Notebooks" });
  await list.getByRole("button", { name: "scratch", exact: true }).hover();
  await page.getByRole("button", { name: "Rename scratch" }).click();
  await page.getByRole("textbox", { name: "New name for scratch" }).fill("working notes");
  await page.getByRole("button", { name: "Rename", exact: true }).click();
  await expect(page).toHaveURL(/\/notebooks\/working%20notes$/);

  await list.getByRole("button", { name: "working notes", exact: true }).hover();
  await page.getByRole("button", { name: "Delete working notes" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("Delete working notes?");
  await dialog.getByRole("button", { name: "Keep it" }).click();
  await expect(list.getByRole("button", { name: "working notes", exact: true })).toBeVisible();

  await list.getByRole("button", { name: "working notes", exact: true }).hover();
  await page.getByRole("button", { name: "Delete working notes" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Delete notebook" }).click();
  await expect(list.getByRole("button", { name: "working notes", exact: true })).toHaveCount(0);
  await expect(list.getByRole("button", { name: "demo", exact: true })).toBeVisible();
});
