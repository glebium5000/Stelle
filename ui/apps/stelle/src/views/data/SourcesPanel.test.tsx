import { fireEvent, screen } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import type { SchemaOut } from "../../api/types";
import { renderWithClient } from "../../test-utils";
import { SourcesPanel, sourceDetail } from "./SourcesPanel";
import { completionSchema } from "./useSchema";

const schema: SchemaOut = {
  sources: [
    {
      name: "transactions",
      kind: "parquet",
      mode: "link",
      status: "ok",
      error: null,
      tables: [
        {
          name: "transactions",
          type: "view",
          row_count: 50000,
          columns: [
            { name: "amount", type: "DECIMAL(12,2)" },
            { name: "ts", type: "TIMESTAMP" },
          ],
        },
      ],
    },
    {
      name: "crm",
      kind: "postgres",
      status: "ok",
      error: null,
      tables: [
        {
          name: "crm.public.users",
          type: "table",
          row_count: 12,
          columns: [{ name: "email", type: "VARCHAR" }],
        },
      ],
    },
  ],
  other_tables: [],
  truncated: false,
  note: null,
};

test("autocomplete gets every table's columns from the one schema call", () => {
  const ns = completionSchema(schema) as Record<string, unknown>;
  expect(ns.transactions).toEqual([
    { label: "amount", detail: "decimal(12,2)", type: "property" },
    { label: "ts", detail: "timestamp", type: "property" },
  ]);
  expect((ns.crm as Record<string, Record<string, unknown>>).public?.users).toEqual([
    { label: "email", detail: "varchar", type: "property" },
  ]);
});

test("the tree shows columns from the schema and profiles a table from its button", () => {
  const onProfile = vi.fn();
  renderWithClient(
    <SourcesPanel
      data={schema}
      loading={false}
      error={null}
      onAdd={() => {}}
      onQueryTable={() => {}}
      onProfileTable={onProfile}
    />,
  );
  fireEvent.click(screen.getByRole("treeitem", { name: /^transactions/ }));
  expect(screen.getByRole("treeitem", { name: /amount/ })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Profile transactions" }));
  expect(onProfile).toHaveBeenCalledWith("transactions");
});

test("a file source says whether it is linked or imported", () => {
  const [transactions, crm] = schema.sources;
  if (!transactions || !crm) throw new Error("fixture");
  expect(sourceDetail(transactions)).toBe("parquet, linked");
  expect(sourceDetail({ ...transactions, mode: "import" })).toBe("parquet, imported");
  expect(sourceDetail(crm)).toBe("postgres");
  expect(sourceDetail({ ...crm, status: "unavailable" })).toBe("unavailable");
});

test("an unavailable source says why under the tree", () => {
  const missing: SchemaOut = {
    ...schema,
    sources: [
      {
        name: "transactions",
        kind: "parquet",
        mode: "link",
        status: "unavailable",
        error: "There's no file at data/transactions.parquet.",
        tables: [],
      },
    ],
  };
  renderWithClient(
    <SourcesPanel
      data={missing}
      loading={false}
      error={null}
      onAdd={() => {}}
      onQueryTable={() => {}}
      onProfileTable={() => {}}
    />,
  );
  const list = screen.getByRole("list", { name: "Unavailable sources" });
  expect(list.textContent).toContain("There's no file at data/transactions.parquet.");
});
