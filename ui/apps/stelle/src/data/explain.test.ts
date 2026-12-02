import { expect, test } from "vitest";
import type { ExplainOut } from "../api/types";
import fixture from "../test-fixtures/explain-join.json";
import {
  codePointToUtf16,
  editorRange,
  explainRows,
  explainSections,
  sentenceParts,
  sourceTables,
} from "./explain";
import { explainIsCurrent } from "./inspector";

const explain = fixture.explain as ExplainOut;

test("code point offsets become UTF-16 offsets after an emoji", () => {
  const text = "-- 📊\nSELECT 1";
  const toUtf16 = codePointToUtf16(text);
  // "📊" is one code point and two UTF-16 units.
  const select = [...text].indexOf("S");
  expect(toUtf16(select)).toBe(text.indexOf("S"));
  expect(toUtf16(0)).toBe(0);
  expect(toUtf16([...text].length)).toBe(text.length);
});

test("plain SQL keeps its offsets", () => {
  const toUtf16 = codePointToUtf16("SELECT 1");
  expect(toUtf16(5)).toBe(5);
});

test("every row's offsets pick out its text in the original SQL", () => {
  const rows = explainRows(explain);
  expect(rows.length).toBeGreaterThan(10);
  const points = [...fixture.sql];
  for (const row of rows) {
    if (row.text) expect(points.slice(row.start, row.end).join("")).toBe(row.text);
  }
});

test("sections come in reading order: the CTE first, then tables, joins, filters, grouping, outputs", () => {
  const titles = explainSections(explain.statement?.query ?? ({} as never)).map((s) => [
    s.title,
    s.depth,
  ]);
  expect(titles).toEqual([
    ["CTE", 0],
    ["Reads", 1],
    ["Grouping", 1],
    ["Outputs", 1],
    ["Reads", 0],
    ["Joins", 0],
    ["Filters", 0],
    ["Grouping", 0],
    ["Outputs", 0],
  ]);
});

test("an editor range adds the statement's start to the converted offsets", () => {
  const explained = { sql: fixture.sql, base: 10 };
  const join = explain.statement?.query?.joins[0];
  if (!join) throw new Error("the fixture has a join");
  const range = editorRange(explained, join.start, join.end);
  const doc = `${" ".repeat(10)}${fixture.sql}`;
  expect(doc.slice(range.from, range.to)).toBe(join.text);
});

test("source tables skip CTEs and list each table once", () => {
  expect(sourceTables(explain)).toEqual(["transactions"]);
});

test("sentences split into text and code", () => {
  expect(sentenceParts("Keeps rows where `amount` is over 100.")).toEqual([
    { code: false, text: "Keeps rows where " },
    { code: true, text: "amount" },
    { code: false, text: " is over 100." },
  ]);
});

test("an explain is current only while its statement is unchanged in the same tab", () => {
  const state = { status: "done", out: explain, tabId: "t1", sql: "SELECT 1", base: 5 } as const;
  expect(explainIsCurrent(state, "t1", "-- x\nSELECT 1;")).toBe(true);
  expect(explainIsCurrent(state, "t1", "-- x\nSELECT 2;")).toBe(false);
  expect(explainIsCurrent(state, "t2", "-- x\nSELECT 1;")).toBe(false);
  expect(explainIsCurrent({ status: "idle" }, "t1", "")).toBe(false);
});
