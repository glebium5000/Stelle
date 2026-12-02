import { render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { App } from "./App";

const answers: Record<string, unknown> = {
  "/api/health": { status: "ok", version: "0.1.0", workspace: "demo" },
  "/api/approvals?status=pending": [],
  "/api/workspace/editor-tabs": { tabs: [], active: null },
  "/api/actions/data_list_sources": {
    status: "ok",
    action: "data_list_sources",
    output: {
      sources: [
        {
          name: "transactions",
          kind: "parquet",
          mode: "link",
          path: "data/transactions.parquet",
          sheet: null,
          read_only: null,
          status: "ok",
          error: null,
          skipped_rows: null,
          tables: [{ name: "transactions", type: "view", row_count: 50000 }],
        },
      ],
      other_tables: [],
    },
  },
  "/api/actions/data_describe_table": {
    status: "ok",
    action: "data_describe_table",
    output: {
      table: "transactions",
      type: "view",
      columns: [{ name: "amount", type: "DECIMAL(12,2)", nullable: true }],
      row_count: 50000,
      sample: { columns: [], rows: [], offset: 0, truncated: false, note: null },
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
