import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type {
  ChartPreview,
  ListChartTemplatesOut,
  NotebookCell,
  RenderedTemplate,
  TemplateInfo,
  TemplateMatch,
} from "../../api/types";
import { renderWithClient } from "../../test-utils";
import { ChartGallery, THUMB_ROWS } from "./ChartGallery";

/** The chart component is tested in @stelle/ui. Here it only has to get the right things. */
const charts: { label: string; rows: unknown; thumbnail: unknown }[] = [];
vi.mock("@stelle/ui", async (original) => {
  const ui = await original<typeof import("@stelle/ui")>();
  return {
    ...ui,
    VegaChart: (props: { label: string; rows?: unknown; thumbnail?: unknown }) => {
      charts.push({ label: props.label, rows: props.rows, thumbnail: props.thumbnail });
      return <div role="img" aria-label={props.label} />;
    },
  };
});

const CELL: NotebookCell = {
  key: "k1",
  kind: "sql",
  id: "ledger",
  data: null,
  source: "select * from ledger_lines",
  state: "fresh",
  queued: false,
  error: null,
  note: null,
  reads: [],
  read_by: [],
  output: {
    key: "a".repeat(32),
    status: "ok",
    stale: false,
    row_count: 9000,
    columns: [
      { name: "line_item", type: "VARCHAR" },
      { name: "amount", type: "DOUBLE" },
      { name: "booked", type: "DATE" },
    ],
    text: null,
    text_truncated: false,
    error: null,
    elapsed_seconds: 0.01,
    finished_at: "2026-12-03T10:00:00Z",
  },
};

function info(id: string, change: Partial<TemplateInfo> = {}): TemplateInfo {
  return {
    id,
    name: id,
    group: "general",
    group_label: "General",
    question: `What does ${id} show?`,
    origin: "builtin",
    slots: [],
    options: [],
    has_prep: false,
    notes: null,
    ...change,
  };
}

const WATERFALL: TemplateMatch = {
  template: info("waterfall", {
    name: "Waterfall",
    group: "finance",
    group_label: "Finance",
    question: "Which items add to the total and which take away from it?",
    has_prep: true,
    notes: "Rows with the same label are added together.",
    slots: [
      { name: "label", kind: "nominal", required: true, label: null, hint: null, with_time: false },
      {
        name: "amount",
        kind: "quantitative",
        required: true,
        label: null,
        hint: "looks like an amount",
        with_time: false,
      },
      {
        name: "order",
        kind: "ordinal",
        required: false,
        label: null,
        hint: null,
        with_time: false,
      },
    ],
    options: [
      {
        name: "top",
        label: "Items to show",
        type: "integer",
        default: 12,
        min: 2,
        max: 40,
        choices: [],
      },
    ],
  }),
  fits: true,
  score: 5.5,
  guesses: [
    {
      slot: "label",
      column: "line_item",
      reason: "Label: `line_item`, text, looks like a line item",
      candidates: ["line_item"],
    },
    {
      slot: "amount",
      column: "amount",
      reason: "Amount: `amount`, a number, looks like an amount",
      candidates: ["amount"],
    },
    { slot: "order", column: null, reason: "Order: left empty", candidates: [] },
  ],
  missing: [],
  blocked: null,
};

const TREND: TemplateMatch = {
  template: info("my_trend", {
    name: "Monthly trend",
    origin: "workspace",
    question: "How does the total move by month?",
    slots: [
      { name: "time", kind: "temporal", required: true, label: null, hint: null, with_time: false },
    ],
  }),
  fits: true,
  score: 3,
  guesses: [
    { slot: "time", column: "booked", reason: "Time: `booked`, a date", candidates: ["booked"] },
  ],
  missing: [],
  blocked: null,
};

const HEATMAP: TemplateMatch = {
  template: info("activity_heatmap", {
    name: "Activity by hour and weekday",
    group: "fraud",
    group_label: "Fraud and AML",
    slots: [
      { name: "time", kind: "temporal", required: true, label: null, hint: null, with_time: true },
    ],
  }),
  fits: false,
  score: 0,
  guesses: [
    {
      slot: "time",
      column: null,
      reason: "Time: needs a timestamp column, with a time of day, and there isn't one free",
      candidates: [],
    },
  ],
  missing: ["time"],
  blocked: null,
};

let listing: ListChartTemplatesOut;
let previewError: ChartPreview["error"] = null;
let requests: { url: string; body: Record<string, unknown> }[] = [];
const RENDERED: RenderedTemplate = {
  template: "waterfall",
  mapping: { label: "line_item", amount: "amount", order: null },
  options: { top: 5 },
  cells: [
    { id: "waterfall_data", language: "sql", source: "select 1", data: null },
    { id: "waterfall", language: "vega-lite", source: "{}", data: "waterfall_data" },
  ],
};

/** Every tile counts as on screen, unless a test says otherwise. */
class SeesEverything {
  constructor(private readonly callback: IntersectionObserverCallback) {}
  observe() {
    queueMicrotask(() =>
      this.callback(
        [{ isIntersecting: true } as IntersectionObserverEntry],
        this as unknown as IntersectionObserver,
      ),
    );
  }
  disconnect() {}
}

beforeEach(() => {
  charts.length = 0;
  requests = [];
  previewError = null;
  vi.stubGlobal("IntersectionObserver", SeesEverything);
  listing = {
    templates: [],
    matches: [WATERFALL, TREND, HEATMAP],
    columns: CELL.output?.columns ?? [],
    problems: [],
    note: null,
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit = {}) => {
      const body = init.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {};
      requests.push({ url, body });
      if (url === "/api/actions/data_list_chart_templates") {
        return Response.json({ status: "ok", action: "x", output: listing });
      }
      if (url === "/api/data/charts/preview") {
        const preview: ChartPreview = {
          rendered: { ...RENDERED, template: String(body.template) },
          spec: { mark: "bar" },
          rows: previewError ? [] : [{ line_item: "Rent", amount: -40 }],
          sampled_rows: 5000,
          total_rows: 9000,
          error: previewError,
        };
        return Response.json(preview);
      }
      if (url === "/api/data/charts/render") return Response.json(RENDERED);
      return Response.json({ code: "not_found", message: "Nothing here." }, { status: 404 });
    }),
  );
});
afterEach(() => {
  // Unmount first, so nothing still on screen asks the real network for a preview.
  cleanup();
  vi.unstubAllGlobals();
});

const sent = (url: string) => requests.filter((r) => r.url === url).map((r) => r.body);

function open(onApply = vi.fn(async () => {})) {
  renderWithClient(
    <ChartGallery
      notebook="books"
      cell={CELL}
      theme="light"
      open
      onOpenChange={() => {}}
      onApply={onApply}
    />,
  );
  return onApply;
}

const tiles = () =>
  within(screen.getByRole("list", { name: "Chart templates" }))
    .getAllByRole("listitem")
    .filter((item) => item.dataset.testid?.startsWith("template-"))
    .map((item) => item.dataset.testid);

test("it shows the templates that fit, best first, each drawn on the cell's rows", async () => {
  open();
  const dialog = await screen.findByRole("dialog", { name: "Charts of ledger" });
  await within(dialog).findByText("2 of 3 templates fit its 3 columns: line_item, amount, booked.");
  expect(tiles()).toEqual(["template-waterfall", "template-my_trend"]);
  // The listing asks about this cell, and for the templates that don't fit too.
  expect(sent("/api/actions/data_list_chart_templates")).toEqual([
    { notebook: "books", cell: "k1", show_all: true },
  ]);
  const tile = screen.getByTestId("template-waterfall");
  expect(within(tile).getByText(WATERFALL.template.question)).toBeTruthy();
  expect(tile.textContent).toContain("label line_item · amount amount");
  // Each preview is the template with its guessed columns, on a few of the cell's rows.
  await within(tile).findByRole("img", { name: "Preview of Waterfall" });
  expect(sent("/api/data/charts/preview")).toContainEqual({
    notebook: "books",
    cell: "k1",
    template: "waterfall",
    mapping: { label: "line_item", amount: "amount", order: null },
    max_rows: THUMB_ROWS,
  });
  expect(charts.find((c) => c.label === "Preview of Waterfall")?.thumbnail).toBeTruthy();
  // A template of your own says so.
  expect(within(screen.getByTestId("template-my_trend")).getByText(/^Yours/)).toBeTruthy();
});

test("a template that doesn't fit is only under Show all, with the slot it is missing", async () => {
  open();
  await screen.findByTestId("template-waterfall");
  expect(screen.queryByTestId("template-activity_heatmap")).toBeNull();
  fireEvent.click(screen.getByRole("switch", { name: "Show all" }));
  const tile = screen.getByTestId("template-activity_heatmap");
  expect(tile.dataset.fits).toBe("false");
  expect(tile.textContent).toContain(
    "Time: needs a timestamp column, with a time of day, and there isn't one free.",
  );
  // It can't be picked, and nothing is drawn for it.
  expect(within(tile).queryByRole("button")).toBeNull();
  expect(sent("/api/data/charts/preview").some((b) => b.template === "activity_heatmap")).toBe(
    false,
  );
});

test("the groups and the search box narrow the list", async () => {
  open();
  await screen.findByTestId("template-waterfall");
  const tab = (name: RegExp) => screen.getByRole("tab", { name });
  expect(tab(/^All/).textContent).toBe("All2");
  expect(tab(/^Finance/).textContent).toBe("Finance1");
  expect(tab(/^Fraud and AML/).textContent).toBe("Fraud and AML0");

  fireEvent.change(screen.getByRole("searchbox", { name: "Search charts" }), {
    target: { value: "month TREND" },
  });
  expect(tiles()).toEqual(["template-my_trend"]);
  expect(tab(/^Finance/).textContent).toBe("Finance0");
  fireEvent.change(screen.getByRole("searchbox", { name: "Search charts" }), {
    target: { value: "nothing like it" },
  });
  expect(screen.getByText('No chart here matches "nothing like it".')).toBeTruthy();
});

test("a group with nothing that fits says how to see the rest", async () => {
  listing = { ...listing, matches: [HEATMAP] };
  open();
  expect(
    await screen.findByText(
      "No template in this group fits these columns. Turn on Show all to see what each one needs.",
    ),
  ).toBeTruthy();
});

test("picking a template shows its columns and settings, and adds it", async () => {
  const onApply = open();
  fireEvent.click(
    within(await screen.findByTestId("template-waterfall")).getByRole("button", {
      name: "Waterfall",
    }),
  );
  // Each slot has a column picker holding the guess, and says why it was picked.
  expect(screen.getByRole("combobox", { name: "Column for Label" }).textContent).toBe("line_item");
  expect(screen.getByRole("combobox", { name: "Column for Amount" }).textContent).toBe("amount");
  expect(screen.getByRole("combobox", { name: "Column for Order" }).textContent).toBe("None");
  expect(screen.getByText("Picked for you: a number, looks like an amount.")).toBeTruthy();
  expect(screen.getByText("ordered, optional")).toBeTruthy();
  expect(screen.getByText("Rows with the same label are added together.")).toBeTruthy();
  expect(
    screen.getByText("Adds two cells under ledger: a SQL cell that does the sums, and the chart."),
  ).toBeTruthy();
  // The bigger preview is drawn from more rows, and says when that isn't all of them.
  await screen.findByRole("img", { name: "Waterfall of ledger" });
  expect(
    screen.getByText(/This preview is drawn from the first 5,000 of 9,000 rows\./),
  ).toBeTruthy();

  // A setting outside its bounds is refused where it is typed.
  const top = screen.getByRole("spinbutton", { name: "Items to show" });
  fireEvent.change(top, { target: { value: "400" } });
  fireEvent.blur(top);
  expect(screen.getByRole("alert").textContent).toBe("A whole number, 2 to 40.");
  fireEvent.change(top, { target: { value: "5" } });
  fireEvent.blur(top);
  expect(screen.queryByRole("alert")).toBeNull();
  await waitFor(() =>
    expect(sent("/api/data/charts/preview")).toContainEqual({
      notebook: "books",
      cell: "k1",
      template: "waterfall",
      mapping: { label: "line_item", amount: "amount", order: null },
      options: { top: 5 },
    }),
  );

  fireEvent.click(screen.getByRole("button", { name: "Add to notebook" }));
  await waitFor(() => expect(onApply).toHaveBeenCalledWith(RENDERED));
  expect(sent("/api/data/charts/render")).toEqual([
    {
      notebook: "books",
      cell: "k1",
      template: "waterfall",
      mapping: { label: "line_item", amount: "amount", order: null },
      options: { top: 5 },
    },
  ]);
});

test("All charts goes back to the list, and a failed add says why", async () => {
  const onApply = open(
    vi.fn(async () => {
      throw new Error("no");
    }),
  );
  fireEvent.click(
    within(await screen.findByTestId("template-waterfall")).getByRole("button", {
      name: "Waterfall",
    }),
  );
  await screen.findByRole("img", { name: "Waterfall of ledger" });
  fireEvent.click(screen.getByRole("button", { name: "Add to notebook" }));
  await waitFor(() => expect(onApply).toHaveBeenCalled());
  expect((await screen.findByRole("alert")).textContent).toBe("Something went wrong. Try again.");
  fireEvent.click(screen.getByRole("button", { name: "All charts" }));
  expect(tiles()).toEqual(["template-waterfall", "template-my_trend"]);
});

test("a preview that can't be made says why, and the template can't be added as it stands", async () => {
  previewError = { code: "query_failed", message: "The amounts couldn't be added up." };
  open();
  const tile = await screen.findByTestId("template-waterfall");
  await within(tile).findByText("No preview: The amounts couldn't be added up.");
  fireEvent.click(within(tile).getByRole("button", { name: "Waterfall" }));
  expect((await screen.findByRole("alert")).textContent).toBe("The amounts couldn't be added up.");
  expect(screen.getByRole("button", { name: "Add to notebook" })).toHaveProperty("disabled", true);
});

test("template files that were skipped are listed with the reason", async () => {
  listing = {
    ...listing,
    problems: [
      {
        path: "charts/templates/broken.yaml",
        message: "This template was skipped: it isn't valid YAML at line 3.",
      },
    ],
  };
  open();
  expect(await screen.findByText("One template file was skipped.")).toBeTruthy();
  expect(screen.getByText("charts/templates/broken.yaml")).toBeTruthy();
  expect(screen.getByText(/it isn't valid YAML at line 3\./)).toBeTruthy();
});

test("a preview is only asked for once its tile has scrolled into view", async () => {
  const watched: { callback: IntersectionObserverCallback; element: Element }[] = [];
  class Observer {
    constructor(private readonly callback: IntersectionObserverCallback) {}
    observe(element: Element) {
      watched.push({ callback: this.callback, element });
    }
    disconnect() {}
  }
  vi.stubGlobal("IntersectionObserver", Observer);
  open();
  const tile = await screen.findByTestId("template-waterfall");
  await waitFor(() => expect(watched.length).toBe(2));
  expect(sent("/api/data/charts/preview")).toEqual([]);
  const mine = watched.find((w) => tile.contains(w.element));
  act(() => {
    mine?.callback(
      [{ isIntersecting: true } as IntersectionObserverEntry],
      {} as IntersectionObserver,
    );
  });
  await within(tile).findByRole("img", { name: "Preview of Waterfall" });
  expect(sent("/api/data/charts/preview").map((b) => b.template)).toEqual(["waterfall"]);
});
