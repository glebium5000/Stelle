import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type {
  ErrorInfo,
  NotebookCell,
  SaveDraft,
  SavedTemplate,
  SlotKind,
  SlotPick,
} from "../../api/types";
import { renderWithClient } from "../../test-utils";
import { SaveTemplateDialog } from "./SaveTemplateDialog";

const CHART: NotebookCell = {
  key: "k9",
  kind: "vega-lite",
  id: "monthly_chart",
  data: "monthly",
  source: '{"mark":"bar"}',
  state: "fresh",
  queued: false,
  error: null,
  note: null,
  reads: [],
  read_by: [],
  output: null,
};

type Body = {
  name: string;
  scope: string;
  replace: boolean;
  slots: { column: string; slot: string | null; kind: string | null; required: boolean }[];
};

let requests: { url: string; body: Body }[] = [];
let draftError: ErrorInfo | null = null;
let saveError: ErrorInfo | null = null;

/** What the server would answer: the id from the name, and every left-out choice filled in. */
function draftFor(body: Body): SaveDraft {
  const id = body.name.toLowerCase().replace(/[^a-z0-9]+/g, "_");
  const columns = [
    { name: "month", type: "DATE" },
    { name: "total", type: "DOUBLE" },
  ];
  type Asked = { column: string; slot?: string | null; kind?: string | null; required?: boolean };
  const asked: Asked[] =
    body.slots.length > 0 ? body.slots : columns.map((c) => ({ column: c.name }));
  const slots: SlotPick[] = asked.map((pick) => ({
    column: pick.column,
    required: pick.required ?? true,
    slot: pick.slot || pick.column,
    kind: (pick.kind as SlotKind | null) ?? (pick.column === "month" ? "temporal" : "quantitative"),
  }));
  const folder =
    body.scope === "user" ? "/home/me/.config/stelle/charts/templates" : "charts/templates";
  return {
    id,
    path: `${folder}/${id}.yaml`,
    yaml: `id: ${id}\nname: ${body.name}\nslots: ${slots.map((s) => s.slot).join(", ")}\n`,
    replaces: body.replace,
    slots,
    columns,
    error: draftError,
  };
}

beforeEach(() => {
  requests = [];
  draftError = null;
  saveError = null;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit = {}) => {
      const body = JSON.parse(String(init.body)) as Body;
      requests.push({ url, body });
      if (url === "/api/data/charts/save-draft") return Response.json(draftFor(body));
      if (url === "/api/data/charts/save") {
        if (saveError) return Response.json(saveError, { status: 409 });
        const draft = draftFor(body);
        const saved: Partial<SavedTemplate> = {
          id: draft.id,
          path: draft.path,
          replaced: body.replace,
          yaml: draft.yaml,
        };
        return Response.json(saved);
      }
      return Response.json({ code: "not_found", message: "Nothing here." }, { status: 404 });
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const sent = (url: string) => requests.filter((r) => r.url === url).map((r) => r.body);
const last = (url: string) => sent(url).at(-1);
const file = () => screen.getByRole("figure", { name: "Template file" });
const saveButton = () => screen.getByRole("button", { name: "Save template" });

function open() {
  const onOpenChange = vi.fn();
  renderWithClient(
    <SaveTemplateDialog notebook="demo" cell={CHART} open onOpenChange={onOpenChange} />,
  );
  return onOpenChange;
}

test("it starts from the chart's id and shows the file it would write", async () => {
  open();
  const dialog = await screen.findByRole("dialog", { name: "Save as template" });
  expect(within(dialog).getByRole("textbox", { name: "Name" })).toHaveProperty(
    "value",
    "Monthly chart",
  );
  await waitFor(() => expect(file().textContent).toContain("id: monthly_chart"));
  expect(within(dialog).getByText("charts/templates/monthly_chart.yaml")).toBeTruthy();
  // Nothing is picked yet, so the server takes every column the spec uses.
  expect(sent("/api/data/charts/save-draft")[0]).toEqual({
    notebook: "demo",
    cell: "k9",
    name: "Monthly chart",
    group: "general",
    question: null,
    slots: [],
    replace: false,
    scope: "workspace",
  });
  // The columns it found are the rows, with the names and kinds it chose.
  const month = screen.getByTestId("slot-month");
  expect(within(month).getByRole("textbox", { name: "Slot name for month" })).toHaveProperty(
    "value",
    "month",
  );
  expect(within(month).getByRole("combobox", { name: "Kind of month" }).textContent).toBe(
    "Date or time",
  );
  expect(saveButton()).toHaveProperty("disabled", false);
});

test("renaming a slot, leaving a column out and making one optional change the file", async () => {
  open();
  await screen.findByTestId("slot-month");
  fireEvent.change(screen.getByRole("textbox", { name: "Slot name for month" }), {
    target: { value: "period" },
  });
  // The file isn't up to date while the change is on its way, so it can't be saved yet.
  expect(saveButton()).toHaveProperty("disabled", true);
  await waitFor(() => expect(file().textContent).toContain("slots: period, total"));
  expect(last("/api/data/charts/save-draft")?.slots).toEqual([
    { column: "month", slot: "period", kind: null, required: true },
    { column: "total", slot: null, kind: null, required: true },
  ]);

  fireEvent.click(screen.getByRole("checkbox", { name: "total is needed" }));
  await waitFor(() =>
    expect(last("/api/data/charts/save-draft")?.slots[1]).toMatchObject({ required: false }),
  );
  fireEvent.click(screen.getByRole("checkbox", { name: "Make total a slot" }));
  await waitFor(() => expect(file().textContent).toContain("slots: period\n"));
  expect(screen.getByRole("textbox", { name: "Slot name for total" })).toHaveProperty(
    "disabled",
    true,
  );

  fireEvent.click(screen.getByRole("checkbox", { name: "Make month a slot" }));
  expect((await screen.findByRole("alert")).textContent).toBe(
    "Pick at least one column to become a slot.",
  );
  expect(saveButton()).toHaveProperty("disabled", true);
});

test("a name that is taken says so, and replacing has to be asked for", async () => {
  draftError = {
    code: "chart_template_exists",
    message:
      "You already have a template saved as monthly_chart. Pick another name, or replace it.",
  };
  open();
  expect((await screen.findByRole("alert")).textContent).toBe(draftError.message);
  expect(saveButton()).toHaveProperty("disabled", true);
  // The file is still shown, so you can see what would replace the old one.
  expect(file().textContent).toContain("id: monthly_chart");

  draftError = null;
  fireEvent.click(
    screen.getByRole("checkbox", { name: "Replace my template of the same name, if there is one" }),
  );
  await waitFor(() => expect(last("/api/data/charts/save-draft")?.replace).toBe(true));
  await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  expect(screen.getByText("Replaces")).toBeTruthy();
});

test("saving writes the template and closes the dialog", async () => {
  const onOpenChange = open();
  await screen.findByTestId("slot-month");
  fireEvent.change(screen.getByRole("textbox", { name: "Name" }), {
    target: { value: "Monthly totals" },
  });
  await waitFor(() => expect(file().textContent).toContain("id: monthly_totals"));
  await waitFor(() => expect(saveButton()).toHaveProperty("disabled", false));
  fireEvent.click(saveButton());
  await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
  expect(sent("/api/data/charts/save")).toEqual([
    {
      notebook: "demo",
      cell: "k9",
      name: "Monthly totals",
      group: "general",
      question: null,
      slots: [],
      replace: false,
      scope: "workspace",
    },
  ]);
});

test("a save the server refuses keeps the dialog open and says why", async () => {
  saveError = { code: "chart_template_exists", message: "monthly_chart was saved a moment ago." };
  const onOpenChange = open();
  await waitFor(() => expect(saveButton()).toHaveProperty("disabled", false));
  fireEvent.click(saveButton());
  expect((await screen.findByRole("alert")).textContent).toBe(
    "monthly_chart was saved a moment ago.",
  );
  expect(onOpenChange).not.toHaveBeenCalled();
});

test("without a name there is nothing to save", async () => {
  open();
  await screen.findByTestId("slot-month");
  const before = sent("/api/data/charts/save-draft").length;
  fireEvent.change(screen.getByRole("textbox", { name: "Name" }), { target: { value: "  " } });
  expect((await screen.findByRole("alert")).textContent).toBe("Give the template a name.");
  expect(saveButton()).toHaveProperty("disabled", true);
  await new Promise((resolve) => setTimeout(resolve, 450));
  expect(sent("/api/data/charts/save-draft")).toHaveLength(before);
});
