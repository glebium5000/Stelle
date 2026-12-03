import { mkdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, type Locator, type Page, test } from "@playwright/test";
import { chartFixtures, type Server, startServer } from "./server";

/** Set to a folder to keep screenshots of the gallery and of every template, light and dark. */
const SHOTS = process.env.STELLE_SCREENSHOT_DIR;
/** One fixture per template, named after it. */
const TEMPLATES = chartFixtures();

let server: Server;
let page: Page;

test.describe.configure({ mode: "serial" });

/** Call an action as the signed-in browser. */
async function action(name: string, args: object) {
  const response = await page.request.post(new URL(`/api/actions/${name}`, page.url()).href, {
    data: args,
  });
  return response.json();
}

test.beforeAll(async ({ browser }) => {
  // The transactions fixture isn't used here, so it stays small.
  server = await startServer(1000, { charts: true });
  page = await browser.newPage({ deviceScaleFactor: SHOTS ? 2 : 1 });
  await page.goto(server.link());
  for (const name of TEMPLATES) {
    const added = await action("data_import_file", {
      path: `data/charts/${name}.csv`,
      name: `${name}_sample`,
      mode: "link",
    });
    expect(added.status, JSON.stringify(added)).toBe("ok");
  }
  for (const notebook of ["charts", "every"]) {
    const ran = await action("data_run_notebook_cell", {
      notebook,
      cell: null,
      scope: "all",
      wait_seconds: 60,
    });
    expect(ran.output?.status, JSON.stringify(ran)).toBe("done");
  }
});

test.afterAll(async () => {
  await page?.close();
  server?.stop();
});

const cell = (id: string): Locator => page.getByTestId(`cell-${id}`);
const gallery = (): Locator => page.getByRole("dialog", { name: /^Charts of / });
const tile = (id: string): Locator => gallery().getByTestId(`template-${id}`);
const drawing = (within: Locator): Locator => within.locator("svg.marks");

async function shot(name: string, target: Locator | Page = page) {
  if (!SHOTS) return;
  mkdirSync(SHOTS, { recursive: true });
  await expect(page.locator("[data-sonner-toast]")).toHaveCount(0, { timeout: 15_000 });
  await target.screenshot({ path: join(SHOTS, `${name}.png`) });
}

async function openNotebook(name: string) {
  await page.getByRole("button", { name: "Notebooks" }).click();
  await page
    .getByRole("list", { name: "Notebooks" })
    .getByRole("button", { name, exact: true })
    .click();
  await expect(page).toHaveURL(new RegExp(`/notebooks/${name}$`));
}

async function openGallery(id: string) {
  await cell(id).scrollIntoViewIfNeeded();
  await cell(id)
    .getByRole("button", { name: `Chart gallery for ${id}` })
    .click();
  await expect(gallery()).toBeVisible();
}

/** Pick a template in the open gallery and add it to the notebook. */
async function add(template: string) {
  await tile(template).getByRole("button").click();
  await expect(drawing(gallery().getByTestId("template-preview"))).toBeVisible();
  await gallery().getByRole("button", { name: "Add to notebook" }).click();
  await expect(gallery()).toHaveCount(0);
}

test("the gallery opens from a result and shows only what fits", async () => {
  await openNotebook("charts");
  await openGallery("sources_sinks_rows");
  await expect(gallery()).toContainText("templates fit its 4 columns");
  // The template made for this shape is offered, with a column guessed for each slot.
  await expect(tile("sources_sinks")).toContainText("coins_delta");
  await expect(drawing(tile("sources_sinks"))).toBeVisible();
  // One that needs four numbers isn't, until everything is shown.
  await expect(tile("candlestick")).toHaveCount(0);
  await shot("gallery-light", gallery());
  await page.emulateMedia({ colorScheme: "dark" });
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(drawing(tile("sources_sinks"))).toHaveCSS("background-color", "rgb(31, 37, 34)");
  await shot("gallery-dark", gallery());
  await page.emulateMedia({ colorScheme: "light" });

  await gallery().getByRole("switch", { name: "Show all" }).click();
  await expect(tile("candlestick")).toContainText("needs a numeric column");
  await expect(tile("candlestick").getByRole("button")).toHaveCount(0);
  await tile("candlestick").scrollIntoViewIfNeeded();
  await expect(gallery().getByText("Drawing the preview.")).toHaveCount(0);
  await shot("gallery-show-all", gallery());

  await gallery().getByRole("searchbox", { name: "Search charts" }).fill("sinks");
  await expect(
    gallery().getByRole("list", { name: "Chart templates" }).locator("> li[data-fits]"),
  ).toHaveCount(1);
  await gallery().getByRole("searchbox", { name: "Search charts" }).fill("");
  await gallery()
    .getByRole("tab", { name: /^Finance/ })
    .click();
  await expect(tile("sources_sinks")).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(gallery()).toHaveCount(0);
});

test("the gallery works from the keyboard and fits a 1280 pixel window", async () => {
  await page.setViewportSize({ width: 1280, height: 720 });
  await cell("stacked_area_rows").scrollIntoViewIfNeeded();
  const opener = cell("stacked_area_rows").getByRole("button", {
    name: "Chart gallery for stacked_area_rows",
  });
  await opener.focus();
  await page.keyboard.press("Enter");
  await expect(gallery()).toBeVisible();
  // Nothing is cut off or needs sideways scrolling.
  const box = await gallery().boundingBox();
  expect(box?.x).toBeGreaterThanOrEqual(0);
  expect((box?.x ?? 0) + (box?.width ?? 0)).toBeLessThanOrEqual(1280);
  expect((box?.y ?? 0) + (box?.height ?? 0)).toBeLessThanOrEqual(720);
  const list = gallery().getByRole("list", { name: "Chart templates" });
  expect(await list.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
  await expect(drawing(tile("stacked_area"))).toBeVisible();
  await shot("gallery-1280", gallery());

  // Arrow keys move between the groups, Tab reaches the tiles, Enter picks one.
  await gallery().getByRole("tab", { name: /^All/ }).focus();
  await page.keyboard.press("ArrowRight");
  await expect(gallery().getByRole("tab", { name: /^Fraud and AML/ })).toBeFocused();
  await gallery()
    .getByRole("tab", { name: /^General/ })
    .focus();
  await expect(tile("stacked_area")).toBeVisible();
  await tile("stacked_area").getByRole("button").focus();
  await page.keyboard.press("Enter");
  await expect(gallery().getByRole("button", { name: "All charts" })).toBeVisible();
  await expect(gallery().getByRole("combobox", { name: "Column for Category" })).toHaveText(
    "product",
  );
  // Escape closes it and nothing was added.
  await page.keyboard.press("Escape");
  await expect(gallery()).toHaveCount(0);
  await expect(cell("stacked_area")).toHaveCount(0);
  await page.setViewportSize({ width: 1440, height: 900 });
});

test("three templates are applied from the gallery and the charts draw", async () => {
  // One with a SQL cell before the chart.
  await openGallery("waterfall_rows");
  await expect(tile("waterfall")).toBeVisible();
  await tile("waterfall").getByRole("button").click();
  await expect(gallery().getByRole("combobox", { name: "Column for Label" })).toHaveText(
    "line_item",
  );
  await expect(gallery()).toContainText("Adds two cells under waterfall_rows");
  await shot("picked-waterfall", gallery());
  // The order column was guessed from its name. Picked by hand, it can be left out,
  // and the picker only offers columns of a kind the slot takes.
  const order = gallery().getByRole("combobox", { name: "Column for Order" });
  await expect(order).toHaveText("line_no");
  await order.click();
  await expect(page.getByRole("option", { name: "line_no" })).toHaveCount(1);
  await expect(page.getByRole("option", { name: "amount", exact: true })).toHaveCount(0);
  await page.getByRole("option", { name: "None" }).click();
  await expect(order).toHaveText("None");
  await expect(drawing(gallery().getByTestId("template-preview"))).toBeVisible();
  await gallery().getByRole("button", { name: "Add to notebook" }).click();
  await expect(gallery()).toHaveCount(0);
  await expect(cell("waterfall_data").getByTestId("cell-state")).toHaveText("Fresh", {
    timeout: 30_000,
  });
  await expect(drawing(cell("waterfall"))).toBeVisible();
  await expect(cell("waterfall_data")).not.toContainText("line_no");

  // One that draws the cell as it is.
  await openGallery("candlestick_rows");
  await add("candlestick");
  await expect(drawing(cell("candlestick"))).toBeVisible();
  await expect(cell("candlestick_data")).toHaveCount(0);

  // One with a setting changed and a column picked by hand.
  await openGallery("anomaly_bands_rows");
  await tile("anomaly_bands").getByRole("button").click();
  const preview = gallery().getByTestId("template-preview");
  await expect(drawing(preview)).toBeVisible();
  const setting = gallery().getByRole("spinbutton").first();
  await setting.fill("100000");
  await setting.press("Enter");
  await expect(gallery().getByRole("alert")).toContainText(/number, \d+ to \d+/);
  await setting.fill("5");
  await setting.press("Enter");
  await expect(gallery().getByRole("alert")).toHaveCount(0);
  await gallery().getByRole("button", { name: "Add to notebook" }).click();
  await expect(gallery()).toHaveCount(0);
  await expect(drawing(cell("anomaly_bands"))).toBeVisible({ timeout: 30_000 });

  // The cells are ordinary SQL and vega-lite cells in the file, and nothing else moved.
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByText("Unsaved changes")).toHaveCount(0);
  const file = readFileSync(join(server.workspace, "notebooks", "charts.md"), "utf8");
  expect(file).toContain("```sql {#waterfall_data}");
  expect(file).toContain("```vega-lite {#waterfall data=waterfall_data}");
  expect(file).toContain("```vega-lite {#candlestick data=candlestick_rows}");
  expect(file).toContain("```vega-lite {#anomaly_bands data=anomaly_bands_data}");
  expect(
    file.startsWith("# Charts\n\n```sql {#ab_test_rows}\nselect * from ab_test_sample\n```\n"),
  ).toBe(true);
  const read = await action("data_read_notebook", { notebook: "charts" });
  expect(read.output.unsaved).toBe(false);
});

test("a chart is saved as a template and offered for another result", async () => {
  await cell("candlestick").scrollIntoViewIfNeeded();
  await cell("candlestick").getByRole("button", { name: "More for candlestick" }).click();
  await page.getByRole("menuitem", { name: "Save as template" }).click();
  const dialog = page.getByRole("dialog", { name: "Save as template" });
  await dialog.getByRole("textbox", { name: "Name", exact: true }).fill("Price candles");
  await expect(dialog.getByRole("figure", { name: "Template file" })).toContainText(
    "id: price_candles",
  );
  await expect(dialog).toContainText("charts/templates/price_candles.yaml");
  await shot("save-as-template", dialog);
  await dialog.getByRole("button", { name: "Save template" }).click();
  await expect(dialog).toHaveCount(0);
  const saved = readFileSync(
    join(server.workspace, "charts", "templates", "price_candles.yaml"),
    "utf8",
  );
  expect(saved).toContain("name: Price candles");
  expect(saved).toContain("{{trade_date|field}}");

  await openGallery("candlestick_rows");
  await gallery()
    .getByRole("tab", { name: /^Yours/ })
    .click();
  await expect(tile("price_candles")).toContainText("Yours");
  await expect(drawing(tile("price_candles"))).toBeVisible();
  await page.keyboard.press("Escape");
});

test("every template draws in light and dark", async () => {
  test.setTimeout(300_000);
  for (const template of TEMPLATES) {
    const applied = await action("data_apply_chart_template", {
      notebook: "every",
      cell: `${template}_rows`,
      template,
    });
    expect(applied.status, JSON.stringify(applied)).toBe("ok");
  }
  const ran = await action("data_run_notebook_cell", {
    notebook: "every",
    cell: null,
    scope: "all",
    wait_seconds: 60,
  });
  expect(ran.output?.status, JSON.stringify(ran)).toBe("done");
  await openNotebook("every");
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    await expect(page.locator("html")).toHaveAttribute("data-theme", scheme);
    for (const template of TEMPLATES) {
      const chart = cell(template);
      await chart.scrollIntoViewIfNeeded();
      await expect(drawing(chart).first()).toHaveCSS(
        "background-color",
        scheme === "dark" ? "rgb(31, 37, 34)" : "rgb(255, 255, 255)",
      );
      await expect(chart.getByRole("alert")).toHaveCount(0);
      await expect(drawing(chart).locator("[role=graphics-symbol]").first()).toBeAttached();
      await shot(`${template}-${scheme}`, chart.getByTestId("chart-area"));
    }
  }
  await page.emulateMedia({ colorScheme: "light" });
});
