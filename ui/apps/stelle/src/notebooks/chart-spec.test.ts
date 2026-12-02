import { expect, test } from "vitest";
import type { Column } from "../api/types";
import {
  buildSpec,
  type ChartForm,
  defaultForm,
  fieldType,
  parseSpec,
  readSpec,
  specText,
} from "./chart-spec";

const COLUMNS: Column[] = [
  { name: "month", type: "DATE" },
  { name: "country", type: "VARCHAR" },
  { name: "payments", type: "BIGINT" },
  { name: "total", type: "DECIMAL(38,2)" },
];

const form = (change: Partial<ChartForm>): ChartForm => ({
  kind: "bar",
  x: "country",
  y: "total",
  colour: null,
  aggregate: "none",
  title: "",
  ...change,
});

test("field types come from DuckDB's column types", () => {
  expect(COLUMNS.map(fieldType)).toEqual(["temporal", "nominal", "quantitative", "quantitative"]);
  expect(fieldType({ name: "ts", type: "TIMESTAMP WITH TIME ZONE" })).toBe("temporal");
  expect(fieldType(undefined)).toBe("nominal");
});

test("bar chart with an aggregate, a colour and a title", () => {
  const spec = buildSpec(
    form({ aggregate: "sum", colour: "country", title: " Total by country " }),
    COLUMNS,
  );
  expect(spec).toEqual({
    title: "Total by country",
    mark: "bar",
    encoding: {
      x: { field: "country", type: "nominal" },
      y: { field: "total", type: "quantitative", aggregate: "sum" },
      color: { field: "country", type: "nominal" },
    },
  });
});

test("line chart over time", () => {
  expect(buildSpec(form({ kind: "line", x: "month" }), COLUMNS)).toEqual({
    mark: "line",
    encoding: {
      x: { field: "month", type: "temporal" },
      y: { field: "total", type: "quantitative" },
    },
  });
});

test("count needs no y field", () => {
  const spec = buildSpec(form({ y: null, aggregate: "count" }), COLUMNS);
  expect(spec.encoding).toEqual({
    x: { field: "country", type: "nominal" },
    y: { aggregate: "count", type: "quantitative" },
  });
});

test("scatter, histogram, heatmap and box plot", () => {
  expect(buildSpec(form({ kind: "scatter", x: "payments" }), COLUMNS)).toEqual({
    mark: "point",
    encoding: {
      x: { field: "payments", type: "quantitative" },
      y: { field: "total", type: "quantitative" },
    },
  });
  expect(buildSpec(form({ kind: "histogram", x: "total", y: "payments" }), COLUMNS)).toEqual({
    mark: "bar",
    encoding: {
      x: { field: "total", type: "quantitative", bin: { maxbins: 30 } },
      y: { aggregate: "count", type: "quantitative" },
    },
  });
  expect(
    buildSpec(form({ kind: "heatmap", x: "country", y: "payments", colour: "total" }), COLUMNS),
  ).toEqual({
    mark: "rect",
    encoding: {
      x: { field: "country", type: "nominal" },
      y: { field: "payments", type: "quantitative", bin: { maxbins: 20 } },
      color: { field: "total", type: "quantitative", aggregate: "sum" },
    },
  });
  expect(buildSpec(form({ kind: "heatmap", y: "month" }), COLUMNS).encoding).toMatchObject({
    color: { aggregate: "count", type: "quantitative" },
  });
  expect(buildSpec(form({ kind: "boxplot", aggregate: "mean" }), COLUMNS)).toEqual({
    mark: { type: "boxplot", extent: 1.5 },
    encoding: {
      x: { field: "country", type: "nominal" },
      y: { field: "total", type: "quantitative" },
    },
  });
});

test("field names with dots and brackets are escaped, and read back", () => {
  const columns: Column[] = [
    { name: "a.b", type: "VARCHAR" },
    { name: "n[0]", type: "INTEGER" },
  ];
  const spec = buildSpec(form({ x: "a.b", y: "n[0]" }), columns);
  expect(spec.encoding).toEqual({
    x: { field: "a\\.b", type: "nominal" },
    y: { field: "n\\[0\\]", type: "quantitative" },
  });
  expect(readSpec(spec)).toMatchObject({ x: "a.b", y: "n[0]" });
});

test("every kind reads back as the form that wrote it", () => {
  const forms: ChartForm[] = [
    form({ aggregate: "mean", colour: "country", title: "Mean total" }),
    form({ kind: "line", x: "month" }),
    form({ kind: "scatter", x: "payments", colour: "country" }),
    form({ kind: "histogram", x: "total", y: null, aggregate: "count" }),
    form({ kind: "heatmap", x: "country", y: "month", colour: "total", aggregate: "max" }),
    form({ kind: "boxplot" }),
  ];
  for (const written of forms) {
    expect(readSpec(buildSpec(written, COLUMNS))).toEqual(written);
  }
});

test("a spec the form couldn't have written reads as null", () => {
  expect(readSpec({ mark: "arc", encoding: {} })).toBeNull();
  expect(readSpec({ layer: [] })).toBeNull();
  expect(readSpec("bar")).toBeNull();
  expect(readSpec({ mark: { type: "line", point: true }, title: { text: "T" } })).toMatchObject({
    kind: "line",
    title: "T",
  });
});

test("the default chart suits the columns", () => {
  expect(defaultForm(COLUMNS)).toEqual(form({ kind: "line", x: "month", y: "payments" }));
  expect(defaultForm(COLUMNS.slice(1))).toMatchObject({ kind: "bar", x: "country", y: "payments" });
  expect(defaultForm([{ name: "country", type: "VARCHAR" }])).toMatchObject({
    y: null,
    aggregate: "count",
  });
  expect(defaultForm([])).toMatchObject({ x: null, y: null });
});

test("parsing a cell's source", () => {
  expect(parseSpec("")).toEqual({});
  expect(parseSpec(' {"mark": "bar"} ')).toEqual({ mark: "bar" });
  expect(parseSpec("[1]")).toBeNull();
  expect(parseSpec("{")).toBeNull();
  expect(specText({ mark: "bar" })).toBe('{\n  "mark": "bar"\n}');
});
