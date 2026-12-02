/** The chart form: six kinds of chart, written as small Vega-Lite specs. */

import { isNumericType } from "@stelle/ui";
import type { Column } from "../api/types";

export const CHART_KINDS = ["line", "bar", "scatter", "histogram", "heatmap", "boxplot"] as const;
export type ChartKind = (typeof CHART_KINDS)[number];

export const KIND_LABELS: Record<ChartKind, string> = {
  line: "Line",
  bar: "Bar",
  scatter: "Scatter",
  histogram: "Histogram",
  heatmap: "Heatmap",
  boxplot: "Box plot",
};

export const AGGREGATES = ["none", "count", "sum", "mean", "median", "min", "max"] as const;
export type Aggregate = (typeof AGGREGATES)[number];

export const AGGREGATE_LABELS: Record<Aggregate, string> = {
  none: "None",
  count: "Count",
  sum: "Sum",
  mean: "Mean",
  median: "Median",
  min: "Min",
  max: "Max",
};

export type ChartForm = {
  kind: ChartKind;
  x: string | null;
  y: string | null;
  colour: string | null;
  aggregate: Aggregate;
  title: string;
};

type FieldType = "quantitative" | "temporal" | "nominal";
type Channel = Record<string, unknown>;
export type Spec = Record<string, unknown>;

const TEMPORAL = /^(DATE|TIMESTAMP|TIME)/i;

export function fieldType(column: Column | undefined): FieldType {
  if (!column) return "nominal";
  if (isNumericType(column.type)) return "quantitative";
  if (TEMPORAL.test(column.type.trim())) return "temporal";
  return "nominal";
}

/** Vega-Lite reads dots and brackets in a field name as a path into the row. */
const escapeField = (name: string) => name.replace(/[.[\]\\]/g, "\\$&");
const unescapeField = (name: string) => name.replace(/\\([.[\]\\])/g, "$1");

function channel(name: string | null, columns: Column[], extra: Channel = {}): Channel | null {
  if (!name) return null;
  const column = columns.find((c) => c.name === name);
  return { field: escapeField(name), type: fieldType(column), ...extra };
}

function measure(form: ChartForm): Channel | null {
  if (form.aggregate === "count") return { aggregate: "count", type: "quantitative" };
  if (!form.y) return null;
  const base: Channel = { field: escapeField(form.y), type: "quantitative" };
  return form.aggregate === "none" ? base : { ...base, aggregate: form.aggregate };
}

/** A sensible first chart for a result: its first two columns, by their types. */
export function defaultForm(columns: Column[]): ChartForm {
  const numeric = columns.filter((c) => fieldType(c) === "quantitative");
  const other = columns.filter((c) => fieldType(c) !== "quantitative");
  const x = other[0] ?? columns[0];
  const y = numeric.find((c) => c.name !== x?.name) ?? null;
  const temporal = fieldType(x) === "temporal";
  return {
    kind: temporal ? "line" : "bar",
    x: x?.name ?? null,
    y: y?.name ?? null,
    colour: null,
    aggregate: y ? "none" : "count",
    title: "",
  };
}

/** The Vega-Lite spec for what the form says. Channels with no field are left out. */
export function buildSpec(form: ChartForm, columns: Column[]): Spec {
  const encoding: Record<string, Channel> = {};
  const put = (name: string, value: Channel | null) => {
    if (value) encoding[name] = value;
  };
  let mark: unknown = form.kind;
  switch (form.kind) {
    case "line":
    case "bar":
      put("x", channel(form.x, columns));
      put("y", measure(form));
      put("color", channel(form.colour, columns));
      break;
    case "scatter":
      mark = "point";
      put("x", channel(form.x, columns));
      put("y", measure(form));
      put("color", channel(form.colour, columns));
      break;
    case "histogram":
      mark = "bar";
      put("x", channel(form.x, columns, { bin: { maxbins: 30 } }));
      put("y", { aggregate: "count", type: "quantitative" });
      put("color", channel(form.colour, columns));
      break;
    case "heatmap": {
      mark = "rect";
      const binned = (name: string | null) => {
        const column = columns.find((c) => c.name === name);
        return channel(
          name,
          columns,
          fieldType(column) === "quantitative" ? { bin: { maxbins: 20 } } : {},
        );
      };
      put("x", binned(form.x));
      put("y", binned(form.y));
      // In a heatmap the colour is the number in each square.
      const aggregate = form.aggregate === "none" ? "sum" : form.aggregate;
      put(
        "color",
        form.colour && aggregate !== "count"
          ? { field: escapeField(form.colour), type: "quantitative", aggregate }
          : { aggregate: "count", type: "quantitative" },
      );
      break;
    }
    case "boxplot":
      mark = { type: "boxplot", extent: 1.5 };
      put("x", channel(form.x, columns));
      put("y", form.y ? { field: escapeField(form.y), type: "quantitative" } : null);
      put("color", channel(form.colour, columns));
      break;
  }
  const spec: Spec = {};
  if (form.title.trim()) spec.title = form.title.trim();
  spec.mark = mark;
  spec.encoding = encoding;
  return spec;
}

export function specText(spec: Spec): string {
  return JSON.stringify(spec, null, 2);
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

function fieldOf(value: unknown): string | null {
  return isRecord(value) && typeof value.field === "string" ? unescapeField(value.field) : null;
}

function aggregateOf(value: unknown): Aggregate {
  const found = isRecord(value) ? value.aggregate : null;
  return (AGGREGATES as readonly unknown[]).includes(found) ? (found as Aggregate) : "none";
}

/**
 * What the form should show for a spec. Null when the spec isn't one the form could
 * have written: the chart still draws, and the form starts over if you use it.
 */
export function readSpec(spec: unknown): ChartForm | null {
  if (!isRecord(spec)) return null;
  const markName = isRecord(spec.mark) ? spec.mark.type : spec.mark;
  const encoding = isRecord(spec.encoding) ? spec.encoding : {};
  const { x, y, color } = encoding;
  let kind: ChartKind;
  if (markName === "line") kind = "line";
  else if (markName === "point" || markName === "circle") kind = "scatter";
  else if (markName === "rect") kind = "heatmap";
  else if (markName === "boxplot") kind = "boxplot";
  else if (markName === "bar") kind = isRecord(x) && x.bin ? "histogram" : "bar";
  else return null;
  const title = isRecord(spec.title) ? spec.title.text : spec.title;
  const form: ChartForm = {
    kind,
    x: fieldOf(x),
    y: fieldOf(y),
    colour: fieldOf(color),
    aggregate: aggregateOf(y),
    title: typeof title === "string" ? title : "",
  };
  if (kind === "heatmap") form.aggregate = aggregateOf(color);
  if (kind === "histogram") form.aggregate = "count";
  return form;
}

/** Parse a chart cell's source. Blank is an empty spec; anything else that isn't an object is null. */
export function parseSpec(source: string): Spec | null {
  if (!source.trim()) return {};
  try {
    const parsed: unknown = JSON.parse(source);
    return isRecord(parsed) ? parsed : null;
  } catch {
    return null;
  }
}
