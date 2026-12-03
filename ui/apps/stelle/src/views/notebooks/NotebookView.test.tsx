import { EditorView } from "@stelle/ui";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { tableFromArrays, tableToIPC } from "apache-arrow";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { CellOutput, NotebookCell, NotebookView as View } from "../../api/types";
import { renderWithClient } from "../../test-utils";
import { NotebookView } from "./NotebookView";

/** The chart component is tested in @stelle/ui. Here it only has to get the right things. */
const charts: { spec: Record<string, unknown>; rows: unknown; label: string; theme: string }[] = [];
vi.mock("@stelle/ui", async (original) => {
  const ui = await original<typeof import("@stelle/ui")>();
  return {
    ...ui,
    VegaChart: (props: {
      spec: Record<string, unknown>;
      rows?: unknown;
      label: string;
      theme: string;
    }) => {
      charts.push({ spec: props.spec, rows: props.rows, label: props.label, theme: props.theme });
      return <div role="img" aria-label={props.label} />;
    },
  };
});

const output = (key: string, change: Partial<CellOutput> = {}): CellOutput => ({
  key,
  status: "ok",
  stale: false,
  row_count: 2,
  columns: [
    { name: "month", type: "DATE" },
    { name: "total", type: "DECIMAL(38,2)" },
  ],
  text: null,
  text_truncated: false,
  error: null,
  elapsed_seconds: 0.02,
  finished_at: "2026-12-02T10:00:00Z",
  ...change,
});

const cell = (key: string, change: Partial<NotebookCell> = {}): NotebookCell => ({
  key,
  kind: "sql",
  id: key,
  data: null,
  source: "",
  state: "stale",
  queued: false,
  error: null,
  note: null,
  reads: [],
  read_by: [],
  output: null,
  ...change,
});

const KEY = "a".repeat(32);

function demo(change: Partial<View> = {}): View {
  return {
    name: "demo",
    path: "notebooks/demo.md",
    version: 1,
    unsaved: false,
    conflict: false,
    sql_schema: "nb_demo",
    kernel: "not_started",
    running: false,
    note: null,
    cells: [
      cell("p1", {
        kind: "prose",
        id: null,
        state: null,
        source: "# Card payments\n\nSome *words*.",
      }),
      cell("monthly", {
        source: "select month, total from payments",
        state: "fresh",
        read_by: [
          { key: "chart", label: "chart" },
          { key: "share", label: "share" },
        ],
        output: output(KEY),
      }),
      cell("chart", {
        kind: "vega-lite",
        data: "monthly",
        state: "fresh",
        source: JSON.stringify({
          title: "By month",
          mark: "bar",
          encoding: {
            x: { field: "month", type: "temporal" },
            y: { field: "total", type: "quantitative" },
          },
        }),
        reads: [{ key: "monthly", label: "monthly" }],
        output: output(KEY),
      }),
      cell("share", {
        kind: "python",
        source: 'stelle.cell("monthly")',
        state: "stale",
        reads: [{ key: "monthly", label: "monthly" }],
        output: output("b".repeat(32), {
          stale: true,
          row_count: null,
          columns: null,
          text: "printed earlier\n",
        }),
      }),
      cell("broken", {
        source: "select * from nowhere",
        state: "error",
        error: { code: "unknown_cell", message: "There's no cell or table called `nowhere`." },
      }),
    ],
    ...change,
  };
}

/** One template that fits `monthly`, and the cells the server says it adds. */
const LINE_TEMPLATE = {
  template: {
    id: "running_balance",
    name: "Running balance",
    group: "finance",
    group_label: "Finance",
    question: "How does the balance build up over time?",
    origin: "builtin",
    slots: [],
    options: [],
    has_prep: true,
    notes: null,
  },
  fits: true,
  score: 4,
  guesses: [],
  missing: [],
  blocked: null,
};
const RENDERED = {
  template: "running_balance",
  mapping: {},
  options: {},
  cells: [
    { id: "running_balance_data", language: "sql", source: "select 1 as n", data: null },
    {
      id: "running_balance",
      language: "vega-lite",
      source: '{"mark": "line"}',
      data: "running_balance_data",
    },
  ],
};

let view: View;
let requests: { method: string; url: string; body: Record<string, unknown> | null }[] = [];

const ok = (body: unknown) => Response.json({ status: "ok", action: "x", output: body });

beforeEach(() => {
  view = demo();
  requests = [];
  charts.length = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit = {}) => {
      const method = init.method ?? "GET";
      const body = init.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : null;
      requests.push({ method, url, body });
      if (url === "/api/actions/data_read_notebook") return ok(view);
      if (url === "/api/actions/data_schema") return ok({ sources: [], other_tables: [] });
      if (url === "/api/actions/data_run_notebook_cell") {
        view = { ...view, running: true };
        return ok({
          status: "running",
          notebook: "demo",
          run_id: "r",
          ran: [],
          cells: [],
          note: null,
        });
      }
      if (url === "/api/data/notebooks/demo/edit") {
        const ops = (body?.ops ?? []) as {
          op: string;
          cell?: string;
          source?: string;
          id?: string;
          data?: string | null;
        }[];
        let cells = view.cells;
        const created: string[] = [];
        for (const op of ops) {
          if (op.op === "set_source") {
            cells = cells.map((c) => (c.key === op.cell ? { ...c, source: op.source ?? "" } : c));
          } else if (op.op === "set_id") {
            cells = cells.map((c) => (c.key === op.cell ? { ...c, id: op.id ?? null } : c));
          } else if (op.op === "delete") {
            cells = cells.filter((c) => c.key !== op.cell);
          } else if (op.op === "insert") {
            const added = cell(`new${cells.length}`, {
              kind: body
                ? ((op as unknown as { kind: NotebookCell["kind"] }).kind ?? "sql")
                : "sql",
              id: op.id ?? "cell_1",
              data: op.data ?? null,
              source: op.source ?? "",
            });
            cells = [...cells, added];
            created.push(added.key);
          }
        }
        view = { ...view, cells, version: view.version + 1, unsaved: true };
        return Response.json({ notebook: view, created });
      }
      if (url === "/api/actions/data_list_chart_templates") {
        return ok({
          templates: [],
          matches: [LINE_TEMPLATE],
          columns: [],
          problems: [],
          note: null,
        });
      }
      if (url === "/api/data/charts/preview") {
        return Response.json({
          rendered: RENDERED,
          spec: { mark: "line" },
          rows: [],
          sampled_rows: 2,
          total_rows: 2,
          error: null,
        });
      }
      if (url === "/api/data/charts/render") return Response.json(RENDERED);
      if (url === "/api/data/notebooks/demo/save") {
        view = { ...view, unsaved: false };
        return Response.json(view);
      }
      if (url === "/api/data/notebooks/demo/resolve") {
        view = { ...view, conflict: false, unsaved: body?.keep === "mine" };
        return Response.json(view);
      }
      if (url === "/api/data/notebooks/demo/discard") {
        view = { ...view, unsaved: false };
        return Response.json(view);
      }
      if (url === "/api/data/notebooks/demo/draft") {
        view = { ...view, draft: null, unsaved: body?.keep === "restore" };
        return Response.json(view);
      }
      if (url === "/api/data/notebooks/demo/cancel") {
        view = { ...view, running: false };
        return Response.json(view);
      }
      if (url === "/api/data/notebooks/demo/close") return Response.json({ closed: "demo" });
      if (url.startsWith(`/api/data/notebooks/demo/outputs/${KEY}/pages`)) {
        const table = tableFromArrays({ month: ["2026-01-01", "2026-02-01"], total: [10.5, 20] });
        return new Response(new Blob([tableToIPC(table, "stream") as BlobPart]));
      }
      return Response.json({ code: "not_found", message: "Nothing here." }, { status: 404 });
    }),
  );
});
afterEach(async () => {
  // Leave the notebook while the stand-in server is still there to hear about it.
  cleanup();
  await new Promise((resolve) => setTimeout(resolve, 0));
  vi.unstubAllGlobals();
});

const posts = (path: string) => requests.filter((r) => r.method === "POST" && r.url === path);
const codeCell = (id: string) => screen.findByTestId(`cell-${id}`);

function editorOf(element: HTMLElement): EditorView {
  const dom = element.querySelector<HTMLElement>(".cm-editor");
  const editor = dom ? EditorView.findFromDOM(dom) : null;
  if (!editor) throw new Error("no editor in this cell");
  return editor;
}

test("shows prose as Markdown and each cell with its state and what it reads", async () => {
  renderWithClient(<NotebookView name="demo" />);
  expect(await screen.findByRole("heading", { name: "Card payments" })).toBeTruthy();
  expect(screen.getByText("words").tagName).toBe("EM");

  const monthly = await codeCell("monthly");
  expect(within(monthly).getByTestId("cell-state").textContent).toBe("Fresh");
  expect(within(monthly).getByRole("textbox", { name: "Cell id" })).toHaveProperty(
    "value",
    "monthly",
  );
  const links = within(monthly).getByTestId("cell-links");
  expect(links.textContent).toBe("read bychartshare");
  expect(editorOf(monthly).state.doc.toString()).toBe("select month, total from payments");
  expect(within(monthly).getByText("2").parentElement?.textContent).toContain("2 rows in 0.02 s");
  expect(within(monthly).getByRole("grid", { name: "Result of monthly" })).toBeTruthy();

  const share = await codeCell("share");
  expect(within(share).getByTestId("cell-state").textContent).toBe("Stale");
  expect(within(share).getByTestId("cell-links").textContent).toBe("readsmonthly");
  expect(within(share).getByTestId("cell-text").textContent).toBe("printed earlier\n");

  const broken = await codeCell("broken");
  expect(within(broken).getByTestId("cell-state").textContent).toBe("Error");
  expect(within(broken).getByRole("alert").textContent).toContain("no cell or table called");
  expect(within(broken).getByRole("alert").textContent).toContain("Error code: unknown_cell");
});

test("Run on a cell runs that cell, and Run all runs the notebook", async () => {
  renderWithClient(<NotebookView name="demo" />);
  const monthly = await codeCell("monthly");
  fireEvent.click(within(monthly).getByRole("button", { name: "Run monthly" }));
  await waitFor(() => expect(posts("/api/actions/data_run_notebook_cell")).toHaveLength(1));
  expect(posts("/api/actions/data_run_notebook_cell")[0]?.body).toEqual({
    notebook: "demo",
    cell: "monthly",
    scope: "cell",
    wait_seconds: 0,
  });
  // While cells run there's a Cancel, and Run all waits.
  const cancel = await screen.findAllByRole("button", { name: "Cancel" });
  expect(screen.getByRole("button", { name: /Run all/ })).toHaveProperty("disabled", true);
  fireEvent.click(cancel[0] as HTMLElement);
  await waitFor(() => expect(posts("/api/data/notebooks/demo/cancel")).toHaveLength(1));

  await waitFor(() =>
    expect(screen.getByRole("button", { name: /Run all/ })).toHaveProperty("disabled", false),
  );
  fireEvent.click(screen.getByRole("button", { name: /Run all/ }));
  await waitFor(() => expect(posts("/api/actions/data_run_notebook_cell")).toHaveLength(2));
  expect(posts("/api/actions/data_run_notebook_cell")[1]?.body).toMatchObject({
    cell: null,
    scope: "all",
  });
});

test("Ctrl+Enter in a cell runs it with what was just typed", async () => {
  renderWithClient(<NotebookView name="demo" />);
  const monthly = await codeCell("monthly");
  const editor = editorOf(monthly);
  editor.dispatch({ changes: { from: editor.state.doc.length, insert: " limit 5" } });
  fireEvent.keyDown(editor.contentDOM, { key: "Enter", code: "Enter", ctrlKey: true });
  await waitFor(() => expect(posts("/api/actions/data_run_notebook_cell")).toHaveLength(1));
  const edits = posts("/api/data/notebooks/demo/edit");
  expect(edits).toHaveLength(1);
  expect(edits[0]?.body).toEqual({
    version: 1,
    ops: [
      { op: "set_source", cell: "monthly", source: "select month, total from payments limit 5" },
    ],
  });
  const order = requests.map((r) => r.url);
  expect(order.indexOf("/api/data/notebooks/demo/edit")).toBeLessThan(
    order.indexOf("/api/actions/data_run_notebook_cell"),
  );
});

test("typing marks the notebook unsaved, and Save writes it", async () => {
  renderWithClient(<NotebookView name="demo" />);
  const monthly = await codeCell("monthly");
  const save = screen.getByRole("button", { name: "Save" });
  expect(save).toHaveProperty("disabled", true);
  expect(screen.getByText("notebooks/demo.md")).toBeTruthy();

  const editor = editorOf(monthly);
  editor.dispatch({ changes: { from: 0, insert: "-- note\n" } });
  expect((await screen.findByRole("status")).textContent).toBe("Unsaved changes");
  fireEvent.click(save);
  await waitFor(() => expect(posts("/api/data/notebooks/demo/save")).toHaveLength(1));
  await waitFor(() => expect(screen.queryByRole("status")).toBeNull());
});

test("a change on disk during unsaved edits asks which to keep", async () => {
  view = demo({ conflict: true, unsaved: true });
  renderWithClient(<NotebookView name="demo" />);
  const banner = (await screen.findByText(/changed on disk while you had unsaved edits/))
    .parentElement as HTMLElement;
  expect(banner.getAttribute("role")).toBe("alert");
  expect(screen.getByRole("button", { name: "Save" })).toHaveProperty("disabled", true);
  fireEvent.click(within(banner).getByRole("button", { name: "Load the file" }));
  await waitFor(() =>
    expect(posts("/api/data/notebooks/demo/resolve")[0]?.body).toEqual({ keep: "disk" }),
  );
  await waitFor(() => expect(screen.queryByText(/changed on disk/)).toBeNull());
});

test("changing a cell's id and deleting a cell send edits", async () => {
  renderWithClient(<NotebookView name="demo" />);
  const share = await codeCell("share");
  const id = within(share).getByRole("textbox", { name: "Cell id" });
  fireEvent.change(id, { target: { value: "top share" } });
  fireEvent.blur(id);
  // Not a name SQL and Python can use: put back, nothing sent.
  expect(id).toHaveProperty("value", "share");
  fireEvent.change(id, { target: { value: "top_share" } });
  fireEvent.blur(id);
  await waitFor(() =>
    expect(posts("/api/data/notebooks/demo/edit")[0]?.body?.ops).toEqual([
      { op: "set_id", cell: "share", id: "top_share" },
    ]),
  );
  expect(await screen.findByTestId("cell-top_share")).toBeTruthy();
});

test("adding a cell puts it after the one above and gives it the next id", async () => {
  renderWithClient(<NotebookView name="demo" />);
  await codeCell("broken");
  const add = screen.getAllByRole("button", { name: "Python" });
  fireEvent.click(add[add.length - 1] as HTMLElement);
  await waitFor(() =>
    expect(posts("/api/data/notebooks/demo/edit")[0]?.body?.ops).toEqual([
      { op: "insert", after: "broken", kind: "python", source: "" },
    ]),
  );
  expect(await screen.findByTestId("cell-cell_1")).toBeTruthy();
});

test("the chart gallery opens from a result and adds the template's cells under it", async () => {
  renderWithClient(<NotebookView name="demo" />);
  const monthly = await codeCell("monthly");
  fireEvent.click(within(monthly).getByRole("button", { name: "Chart gallery for monthly" }));
  const dialog = await screen.findByRole("dialog", { name: "Charts of monthly" });
  // The gallery asks about the cell by its key, so an edited id doesn't matter.
  expect(posts("/api/actions/data_list_chart_templates")[0]?.body).toEqual({
    notebook: "demo",
    cell: "monthly",
    show_all: true,
  });
  fireEvent.click(await within(dialog).findByRole("button", { name: "Running balance" }));
  fireEvent.click(within(dialog).getByRole("button", { name: "Add to notebook" }));

  // The SQL cell goes in right under the charted cell, and the chart right under that.
  await waitFor(() => expect(posts("/api/data/notebooks/demo/edit")).toHaveLength(2));
  const [first, second] = posts("/api/data/notebooks/demo/edit").map((r) => r.body?.ops);
  expect(first).toEqual([
    {
      op: "insert",
      after: "monthly",
      kind: "sql",
      source: "select 1 as n",
      id: "running_balance_data",
      data: null,
    },
  ]);
  const prep = view.cells.find((c) => c.id === "running_balance_data");
  expect(second).toEqual([
    {
      op: "insert",
      after: prep?.key,
      kind: "vega-lite",
      source: '{"mark": "line"}',
      id: "running_balance",
      data: "running_balance_data",
    },
  ]);
  // The gallery closes, and the new SQL cell is run so the chart has rows to draw.
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await waitFor(() =>
    expect(posts("/api/actions/data_run_notebook_cell")[0]?.body).toMatchObject({
      cell: prep?.key,
      scope: "cell",
    }),
  );
  expect(await screen.findByTestId("cell-running_balance")).toBeTruthy();
});

test("a result with no id can't open the gallery, and says what to do", async () => {
  view = {
    ...view,
    cells: view.cells.map((c) => (c.key === "monthly" ? { ...c, id: null } : c)),
  };
  renderWithClient(<NotebookView name="demo" />);
  const button = await screen.findByRole("button", { name: "Chart gallery for SQL cell" });
  expect(button).toHaveProperty("disabled", true);
  expect(button.getAttribute("title")).toBe("Give the cell an id first, so a chart can read it.");
});

test("a chart draws its cell's rows with the spec from the notebook", async () => {
  renderWithClient(<NotebookView name="demo" />);
  const chart = await codeCell("chart");
  await waitFor(() => expect(charts.length).toBeGreaterThan(0));
  const last = charts[charts.length - 1];
  expect(last?.spec).toMatchObject({ title: "By month", mark: "bar" });
  // Decimals arrive as numbers, so the chart can add them up.
  expect(last?.rows).toEqual([
    { month: "2026-01-01", total: 10.5 },
    { month: "2026-02-01", total: 20 },
  ]);
  expect(last?.theme).toBe("light");
  expect(within(chart).getByRole("img", { name: "Chart chart of monthly" })).toBeTruthy();
  // The form shows what the spec says.
  const form = within(chart).getByRole("group", { name: "Chart form" });
  expect(within(form).getByRole("combobox", { name: "Chart" }).textContent).toBe("Bar");
  expect(within(form).getByRole("combobox", { name: "X" }).textContent).toBe("month");
  expect(within(form).getByRole("combobox", { name: "Y" }).textContent).toBe("total");
  expect(within(form).getByRole("textbox", { name: "Title" })).toHaveProperty("value", "By month");
});

test("changing the chart's title in the form rewrites the spec", async () => {
  renderWithClient(<NotebookView name="demo" />);
  const chart = await codeCell("chart");
  const title = within(chart).getByRole("textbox", { name: "Title" });
  fireEvent.change(title, { target: { value: "Totals" } });
  fireEvent.blur(title);
  await waitFor(() => expect(posts("/api/data/notebooks/demo/edit")).toHaveLength(1), {
    timeout: 3000,
  });
  const ops = (posts("/api/data/notebooks/demo/edit")[0]?.body?.ops ?? []) as { source: string }[];
  const op = ops[0];
  expect(JSON.parse(op?.source ?? "{}")).toEqual({
    title: "Totals",
    mark: "bar",
    encoding: {
      x: { field: "month", type: "temporal" },
      y: { field: "total", type: "quantitative" },
    },
  });
});

test("a chart whose cell hasn't run offers to run it", async () => {
  view = demo();
  view.cells = view.cells.map((c) =>
    c.key === "monthly" || c.key === "chart" ? { ...c, state: "stale", output: null } : c,
  );
  renderWithClient(<NotebookView name="demo" />);
  const chart = await codeCell("chart");
  expect(within(chart).getByText(/monthly hasn't run yet/)).toBeTruthy();
  fireEvent.click(within(chart).getByRole("button", { name: "Run monthly" }));
  await waitFor(() =>
    expect(posts("/api/actions/data_run_notebook_cell")[0]?.body).toMatchObject({
      cell: "monthly",
      scope: "cell",
    }),
  );
  expect(charts).toHaveLength(0);
});

test("clicking prose opens it for editing, and leaving sends the change", async () => {
  renderWithClient(<NotebookView name="demo" />);
  fireEvent.click(await screen.findByRole("button", { name: "Edit this text" }));
  const section = await screen.findByRole("region", { name: "Text cell, editing" });
  const editor = editorOf(section);
  expect(editor.state.doc.toString()).toBe("# Card payments\n\nSome *words*.");
  editor.dispatch({ changes: { from: 2, to: 15, insert: "Payments" } });
  fireEvent.keyDown(editor.contentDOM, { key: "Escape", code: "Escape" });
  expect(await screen.findByRole("heading", { name: "Payments" })).toBeTruthy();
  await waitFor(() =>
    expect(posts("/api/data/notebooks/demo/edit")[0]?.body?.ops).toEqual([
      { op: "set_source", cell: "p1", source: "# Payments\n\nSome *words*." },
    ]),
  );
});

test("a notebook that isn't there shows the server's message", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json(
        { code: "notebook_not_found", message: "There's no notebook called 'gone'." },
        { status: 404 },
      ),
    ),
  );
  renderWithClient(<NotebookView name="gone" />);
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("There's no notebook called 'gone'.");
  expect(alert.textContent).toContain("Error code: notebook_not_found");
});

test("leaving the notebook tells the server, so it can stop Python", async () => {
  const { unmount } = renderWithClient(<NotebookView name="demo" />);
  await codeCell("monthly");
  unmount();
  await waitFor(() => expect(posts("/api/data/notebooks/demo/close")).toHaveLength(1));
});

test("edits kept from before a restart are offered back", async () => {
  view = demo({ draft: { written_at: "2026-12-02T09:30:00Z", file_changed: true } });
  renderWithClient(<NotebookView name="demo" />);
  const banner = (await screen.findByText(/unsaved edits to this notebook from/))
    .parentElement as HTMLElement;
  expect(banner.textContent).toContain("The file has changed since");
  fireEvent.click(within(banner).getByRole("button", { name: "Restore edits" }));
  await waitFor(() =>
    expect(posts("/api/data/notebooks/demo/draft")[0]?.body).toEqual({ keep: "restore" }),
  );
  await waitFor(() => expect(screen.queryByText(/unsaved edits to this notebook from/)).toBeNull());
  expect((await screen.findByRole("status")).textContent).toBe("Unsaved changes");
});

test("Discard changes asks first, then goes back to the file", async () => {
  view = demo({ unsaved: true });
  renderWithClient(<NotebookView name="demo" />);
  fireEvent.click(await screen.findByRole("button", { name: "Discard changes" }));
  const dialog = await screen.findByRole("dialog");
  fireEvent.click(within(dialog).getByRole("button", { name: "Keep them" }));
  expect(posts("/api/data/notebooks/demo/discard")).toHaveLength(0);
  fireEvent.click(screen.getByRole("button", { name: "Discard changes" }));
  fireEvent.click(
    within(await screen.findByRole("dialog")).getByRole("button", { name: "Discard changes" }),
  );
  await waitFor(() => expect(posts("/api/data/notebooks/demo/discard")).toHaveLength(1));
  await waitFor(() => expect(screen.queryByRole("button", { name: "Discard changes" })).toBeNull());
});
