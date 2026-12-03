import { screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { Approval, NotebookView } from "../../api/types";
import { renderWithClient } from "../../test-utils";
import { ApprovalsView } from "./ApprovalsView";

function approval(id: string, change: Partial<Approval> = {}): Approval {
  return {
    id,
    action: "data_propose_cell",
    action_class: "write",
    args: {
      notebook: "demo",
      cell: "total",
      language: "sql",
      source: "select 0 as total",
      after: null,
      data: null,
    },
    summary: "Add or change SQL cell total in notebook demo",
    actor: "mcp:claude-code",
    created_at: "2026-12-02T10:00:00Z",
    status: "pending",
    decided_by: null,
    decided_at: null,
    result: null,
    error: null,
    args_held_in_memory: false,
    ...change,
  };
}

const DIFF = [
  "--- a/notebooks/demo.md",
  "+++ b/notebooks/demo.md",
  "@@ -1,3 +1,3 @@",
  " ```sql {#total}",
  "-select sum(n) as total from numbers",
  "+select 0 as total",
  " ```",
].join("\n");

let approvals: Approval[] = [];
let requests: { url: string; body: unknown }[] = [];
let diffResponse: unknown = null;
let applyResponse: unknown = null;
let draftResponse: unknown = null;

const CELLS_DIFF = [
  "--- a/notebooks/demo.md",
  "+++ b/notebooks/demo.md",
  "@@ -3,0 +4,8 @@",
  "+```sql {#waterfall_data}",
  "+select line_item, sum(amount) as amount from ledger group by 1",
  "+```",
  "+",
  "+```vega-lite {#waterfall data=waterfall_data}",
  '+{"mark": "bar"}',
  "+```",
].join("\n");
const TEMPLATE_YAML = "id: monthly_totals\nname: Monthly totals\ngroup: finance\n";

beforeEach(() => {
  approvals = [];
  requests = [];
  applyResponse = {
    notebook: "demo",
    path: "notebooks/demo.md",
    cells: [
      { id: "waterfall_data", language: "sql", source: "select 1", data: null },
      { id: "waterfall", language: "vega-lite", source: "{}", data: "waterfall_data" },
    ],
    diff: CELLS_DIFF,
    error: null,
  };
  draftResponse = {
    id: "monthly_totals",
    path: "charts/templates/monthly_totals.yaml",
    yaml: TEMPLATE_YAML,
    replaces: false,
    slots: [],
    columns: [],
    error: null,
  };
  diffResponse = {
    notebook: "demo",
    path: "notebooks/demo.md",
    change: "changed",
    creates_notebook: false,
    diff: DIFF,
    error: null,
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit = {}) => {
      requests.push({ url, body: init.body ? JSON.parse(String(init.body)) : null });
      if (url === "/api/approvals") return Response.json(approvals);
      if (url.startsWith("/api/allowances")) return Response.json({ allowed: [] });
      if (url === "/api/data/notebooks/proposal-diff") return Response.json(diffResponse);
      if (url === "/api/data/charts/apply-diff") return Response.json(applyResponse);
      if (url === "/api/data/charts/save-draft") return Response.json(draftResponse);
      if (url === "/api/actions/data_read_notebook") {
        const view: Partial<NotebookView> = {
          name: "demo",
          cells: [
            {
              key: "c1",
              kind: "python",
              id: "helper",
              data: null,
              source: "import os\nprint(os.getcwd())",
              state: "stale",
              queued: false,
              error: null,
              note: null,
              reads: [],
              read_by: [],
              output: null,
            },
          ],
        };
        return Response.json({ status: "ok", action: "data_read_notebook", output: view });
      }
      return Response.json({ code: "not_found", message: "Nothing here." }, { status: 404 });
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

test("a waiting cell proposal shows the change to the file as a diff", async () => {
  approvals = [approval("ap_000000000001")];
  renderWithClient(<ApprovalsView />);
  const item = await screen.findByRole("listitem", {
    name: "Add or change SQL cell total in notebook demo",
  });
  const diff = await within(item).findByRole("figure", {
    name: "Change proposed by ap_000000000001",
  });
  expect(within(item).getByText("Approving makes this change to notebooks/demo.md:")).toBeTruthy();
  const added = diff.querySelectorAll('[data-line="added"]');
  const removed = diff.querySelectorAll('[data-line="removed"]');
  expect(Array.from(added).map((n) => n.textContent)).toEqual(["+select 0 as total"]);
  expect(Array.from(removed).map((n) => n.textContent)).toEqual([
    "-select sum(n) as total from numbers",
  ]);
  // The file names at the top aren't changes.
  expect(diff.querySelectorAll('[data-line="file"]')).toHaveLength(2);
  // The diff is worked out from the stored arguments.
  const asked = requests.find((r) => r.url === "/api/data/notebooks/proposal-diff");
  expect(asked?.body).toMatchObject({
    notebook: "demo",
    cell: "total",
    language: "sql",
    source: "select 0 as total",
  });
  // The arguments are still there, folded away.
  expect(within(item).getByText("Arguments")).toBeTruthy();
});

test("a proposal for a new notebook says so", async () => {
  approvals = [approval("ap_000000000002")];
  diffResponse = {
    notebook: "fresh",
    path: "notebooks/fresh.md",
    change: "added",
    creates_notebook: true,
    diff: "--- /dev/null\n+++ b/notebooks/fresh.md\n@@ -0,0 +1 @@\n+# fresh",
    error: null,
  };
  renderWithClient(<ApprovalsView />);
  expect(
    await screen.findByText("Approving creates notebooks/fresh.md with this in it:"),
  ).toBeTruthy();
});

test("a proposal that can't be applied says why", async () => {
  approvals = [approval("ap_000000000003")];
  diffResponse = {
    notebook: "demo",
    path: "notebooks/demo.md",
    change: "unchanged",
    creates_notebook: false,
    diff: "",
    error: { code: "cell_not_found", message: "There's no cell 'nope' in demo." },
  };
  renderWithClient(<ApprovalsView />);
  expect(await screen.findByText(/This can't be applied as things stand/)).toBeTruthy();
});

test("a Python proposal is previewed as Python", async () => {
  approvals = [
    approval("ap_000000000004", {
      action: "data_propose_python_cell",
      action_class: "destructive",
      args: { notebook: "demo", cell: "helper", source: "print(1)", after: null },
    }),
  ];
  renderWithClient(<ApprovalsView />);
  await screen.findByRole("figure", { name: "Change proposed by ap_000000000004" });
  const asked = requests.find((r) => r.url === "/api/data/notebooks/proposal-diff");
  expect(asked?.body).toMatchObject({ language: "python", cell: "helper", source: "print(1)" });
});

test("an approved proposal shows the diff that was applied", async () => {
  approvals = [
    approval("ap_000000000005", {
      status: "approved",
      decided_by: "ui",
      decided_at: "2026-12-02T10:05:00Z",
      result: { notebook: "demo", change: "changed", diff: DIFF },
    }),
  ];
  renderWithClient(<ApprovalsView />);
  const diff = await screen.findByRole("figure", { name: "Change made by ap_000000000005" });
  expect(diff.querySelectorAll('[data-line="added"]')).toHaveLength(1);
  expect(requests.some((r) => r.url === "/api/data/notebooks/proposal-diff")).toBe(false);
});

test("a waiting Python run shows the code it would run, and a warning", async () => {
  approvals = [
    approval("ap_000000000006", {
      action: "data_run_python_cell",
      action_class: "destructive",
      args: { notebook: "demo", cell: "helper", wait_seconds: 10 },
      summary: "Run Python cell helper in notebook demo",
    }),
  ];
  renderWithClient(<ApprovalsView />);
  const code = await screen.findByRole("figure", { name: "Code ap_000000000006 would run" });
  expect(code.textContent).toBe("import os\nprint(os.getcwd())");
  expect(screen.getByText(/Approving runs this code as you/)).toBeTruthy();
});

test("a waiting SQL run shows the SQL, and a Python cell sent to the SQL action says it won't run", async () => {
  approvals = [
    approval("ap_000000000007", {
      action: "data_run_notebook_cell",
      args: { notebook: "demo", cell: "helper", scope: "cell", wait_seconds: 10 },
      summary: "Run cell helper in notebook demo, and the SQL cells that read it",
    }),
  ];
  renderWithClient(<ApprovalsView />);
  const code = await screen.findByRole("figure", { name: "Code ap_000000000007 would run" });
  expect(code.textContent).toBe("import os\nprint(os.getcwd())");
  expect(screen.getByText(/Approving runs nothing/)).toBeTruthy();
  expect(screen.queryByText(/Approving runs this code as you/)).toBeNull();
});

const applyRequest = (id: string, change: Partial<Approval> = {}) =>
  approval(id, {
    action: "data_apply_chart_template",
    args: { notebook: "demo", cell: "ledger", template: "waterfall", mapping: {}, options: {} },
    summary: "Add the waterfall chart of cell ledger to notebook demo",
    ...change,
  });

const saveRequest = (id: string, change: Partial<Approval> = {}) =>
  approval(id, {
    action: "data_save_chart_template",
    args: { notebook: "demo", cell: "chart", name: "Monthly totals", group: "finance" },
    summary: "Save chart chart of notebook demo as the template 'Monthly totals'",
    ...change,
  });

test("a waiting chart template shows the cells it would add", async () => {
  approvals = [applyRequest("ap_000000000021")];
  renderWithClient(<ApprovalsView />);
  const item = await screen.findByRole("listitem", {
    name: "Add the waterfall chart of cell ledger to notebook demo",
  });
  const diff = await within(item).findByRole("figure", {
    name: "Cells ap_000000000021 would add",
  });
  expect(item.textContent).toContain(
    "Approving adds these 2 cells to notebooks/demo.md: waterfall_data, waterfall",
  );
  const added = Array.from(diff.querySelectorAll('[data-line="added"]')).map((n) => n.textContent);
  expect(added).toContain("+```sql {#waterfall_data}");
  expect(added).toContain("+```vega-lite {#waterfall data=waterfall_data}");
  // The cells are worked out from the stored arguments, as they would be on approval.
  const asked = requests.find((r) => r.url === "/api/data/charts/apply-diff");
  expect(asked?.body).toEqual({
    notebook: "demo",
    cell: "ledger",
    template: "waterfall",
    mapping: {},
    options: {},
  });
  expect(within(item).getByText("Arguments")).toBeTruthy();
});

test("a chart template that no longer fits says why", async () => {
  approvals = [applyRequest("ap_000000000022")];
  applyResponse = {
    notebook: "demo",
    path: "notebooks/demo.md",
    cells: [],
    diff: "",
    error: {
      code: "cell_not_runnable",
      message: "`ledger` has no table yet, so its columns aren't known. Run it, then pick a chart.",
    },
  };
  renderWithClient(<ApprovalsView />);
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toBe(
    "This can't be applied as things stand: `ledger` has no table yet, so its columns aren't known. Run it, then pick a chart.",
  );
});

test("an applied chart template keeps the diff of what it added", async () => {
  approvals = [
    applyRequest("ap_000000000023", {
      status: "approved",
      decided_by: "ui",
      decided_at: "2026-12-02T10:01:00Z",
      result: { diff: CELLS_DIFF },
    }),
  ];
  renderWithClient(<ApprovalsView />);
  const diff = await screen.findByRole("figure", { name: "Change made by ap_000000000023" });
  expect(diff.textContent).toContain("{#waterfall data=waterfall_data}");
  expect(requests.some((r) => r.url === "/api/data/charts/apply-diff")).toBe(false);
});

test("a waiting save shows the template file it would write", async () => {
  approvals = [saveRequest("ap_000000000024")];
  renderWithClient(<ApprovalsView />);
  const item = await screen.findByRole("listitem", {
    name: "Save chart chart of notebook demo as the template 'Monthly totals'",
  });
  const file = await within(item).findByRole("figure", {
    name: "Template ap_000000000024 would save",
  });
  expect(file.textContent).toBe(TEMPLATE_YAML);
  expect(
    within(item).getByText(
      "Approving writes this template to charts/templates/monthly_totals.yaml:",
    ),
  ).toBeTruthy();
  // An MCP client's save only goes to the workspace, so that is the file worked out.
  const asked = requests.find((r) => r.url === "/api/data/charts/save-draft");
  expect(asked?.body).toEqual({
    notebook: "demo",
    cell: "chart",
    name: "Monthly totals",
    group: "finance",
    scope: "workspace",
  });
});

test("a save that would replace a template, or can't be made, says so", async () => {
  approvals = [saveRequest("ap_000000000025")];
  draftResponse = { ...(draftResponse as object), replaces: true };
  const first = renderWithClient(<ApprovalsView />);
  expect(
    await screen.findByText(
      "Approving replaces your template charts/templates/monthly_totals.yaml with this:",
    ),
  ).toBeTruthy();
  first.unmount();

  draftResponse = {
    ...(draftResponse as object),
    replaces: false,
    error: {
      code: "chart_template_exists",
      message:
        "You already have a template saved as monthly_totals. Pick another name, or replace it.",
    },
  };
  renderWithClient(<ApprovalsView />);
  expect((await screen.findByRole("alert")).textContent).toBe(
    "This can't be saved as things stand: You already have a template saved as monthly_totals. Pick another name, or replace it.",
  );
  // The file is still shown.
  expect(screen.getByRole("figure", { name: "Template ap_000000000025 would save" })).toBeTruthy();
});

test("a saved template keeps the file that was written", async () => {
  approvals = [
    saveRequest("ap_000000000026", {
      status: "approved",
      decided_by: "ui",
      decided_at: "2026-12-02T10:01:00Z",
      result: { id: "monthly_totals", yaml: TEMPLATE_YAML },
    }),
  ];
  renderWithClient(<ApprovalsView />);
  const file = await screen.findByRole("figure", { name: "Template saved by ap_000000000026" });
  expect(file.textContent).toBe(TEMPLATE_YAML);
});
