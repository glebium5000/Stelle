import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { App } from "./App";

const answers: Record<string, unknown> = {
  "/api/health": { status: "ok", version: "0.1.0", workspace: "demo" },
  "/api/approvals": [],
  "/api/allowances": { allowed: [] },
  "/api/workspace/editor-tabs": { tabs: [], active: null },
  "/api/actions/data_schema": {
    status: "ok",
    action: "data_schema",
    output: {
      sources: [
        {
          name: "transactions",
          kind: "parquet",
          status: "ok",
          error: null,
          tables: [
            {
              name: "transactions",
              type: "view",
              row_count: 50000,
              columns: [{ name: "amount", type: "DECIMAL(12,2)" }],
            },
          ],
        },
      ],
      other_tables: [],
      truncated: false,
      note: null,
    },
  },
};

beforeEach(() => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      const body = answers[url];
      return body === undefined
        ? Response.json({ code: "not_found", message: "Nothing here." }, { status: 404 })
        : Response.json(body);
    }),
  );
});

afterEach(() => vi.unstubAllGlobals());

test("opens on the Data view with sources, an editor tab and the tool rail", async () => {
  render(<App />);
  expect(await screen.findByRole("treeitem", { name: /transactions/ })).toBeTruthy();
  expect(screen.getByRole("tab", { name: "Query 1" })).toBeTruthy();
  expect(screen.getByRole("navigation", { name: "Tools" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Data" }).getAttribute("aria-current")).toBe("page");
  expect(screen.getByRole("button", { name: /Run/ })).toBeTruthy();
});

test("a new request bumps the count and shows a toast that leads to Approvals", async () => {
  window.history.pushState(null, "", "/data");
  render(<App />);
  await screen.findByRole("treeitem", { name: /transactions/ });
  answers["/api/approvals"] = [
    {
      id: "ap_000000000001",
      action: "data_create_table",
      action_class: "write",
      args: { name: "big", sql: "SELECT 1" },
      summary: "Create table big from: SELECT 1",
      actor: "mcp:claude-code",
      created_at: "2026-12-02T10:00:00Z",
      status: "pending",
      decided_by: null,
      decided_at: null,
      result: null,
      error: null,
      args_held_in_memory: false,
    },
  ];
  expect(
    await screen.findByText(
      "mcp:claude-code asks to: Create table big from: SELECT 1",
      {},
      { timeout: 5000 },
    ),
  ).toBeTruthy();
  expect(screen.getByRole("button", { name: "Approvals, 1 waiting" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Review" }));
  expect(await screen.findByRole("heading", { name: "Approvals" })).toBeTruthy();
  expect(window.location.pathname).toBe("/approvals");
  answers["/api/approvals"] = [];
});

test("the rail opens the audit log", async () => {
  window.history.pushState(null, "", "/data");
  answers["/api/audit/entries?offset=0&limit=50"] = {
    total: 0,
    offset: 0,
    entries: [],
    tools: [],
    actors: [],
  };
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Audit log" }));
  expect(await screen.findByText(/Nothing logged yet/)).toBeTruthy();
  expect(window.location.pathname).toBe("/audit");
});
