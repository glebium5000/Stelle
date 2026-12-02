import { CompletionContext } from "@codemirror/autocomplete";
import { EditorState } from "@codemirror/state";
import { expect, test } from "vitest";
import { columnCompletion, referencedTables, tableColumns } from "./sql-completion";

const schema = {
  transactions: [
    { label: "amount", detail: "decimal(12,2)" },
    { label: "country", detail: "varchar" },
  ],
  crm: { public: { users: ["user_id", "email"] } },
};

test("tables are found by full name and by last part", () => {
  const map = tableColumns(schema);
  expect(map.get("transactions")?.map((c) => c.label)).toEqual(["amount", "country"]);
  expect(map.get("crm.public.users")?.map((c) => c.label)).toEqual(["user_id", "email"]);
  expect(map.get("users")?.map((c) => c.label)).toEqual(["user_id", "email"]);
});

test("FROM and JOIN targets are read from the statement", () => {
  expect(
    referencedTables(
      'select * from Transactions t join "crm"."public".users u on u.user_id = t.id',
    ),
  ).toEqual(["transactions", "crm.public.users"]);
});

function complete(doc: string, pos = doc.indexOf("|")) {
  const text = doc.replace("|", "");
  const state = EditorState.create({ doc: text });
  return columnCompletion(() => schema)(new CompletionContext(state, pos, false));
}

test("columns of the statement's tables complete before FROM", () => {
  const result = complete("SELECT am| FROM transactions");
  expect(result?.from).toBe(7);
  expect(result?.options.map((o) => o.label)).toEqual(["amount", "country"]);
});

test("only the current statement counts", () => {
  expect(
    complete("SELECT * FROM transactions; SELECT us| FROM crm.public.users")?.options.map(
      (o) => o.label,
    ),
  ).toEqual(["user_id", "email"]);
});

test("nothing extra after a dot or without a known table", () => {
  expect(complete("SELECT t.am| FROM transactions t")).toBeNull();
  expect(complete("SELECT am| FROM nowhere")).toBeNull();
});
