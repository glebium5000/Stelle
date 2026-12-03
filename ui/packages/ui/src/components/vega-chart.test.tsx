import { render, screen, waitFor } from "@testing-library/react";
import { createRef } from "react";
import { beforeEach, expect, test, vi } from "vitest";
import {
  blockedLoader,
  type ChartHandle,
  chartConfig,
  thumbnailSpec,
  VegaChart,
} from "./vega-chart";

type Call = { spec: Record<string, unknown>; options: Record<string, unknown> };
const calls: Call[] = [];
let failWith: Error | null = null;
let finalized = 0;

vi.mock("vega-embed", () => ({
  default: vi.fn(
    async (_el: HTMLElement, spec: Record<string, unknown>, options: Record<string, unknown>) => {
      if (failWith) throw failWith;
      calls.push({ spec, options });
      return {
        view: {
          toSVG: async () => "<svg>chart</svg>",
          toImageURL: async (kind: string, scale: number) => `data:image/${kind};scale=${scale}`,
        },
        finalize: () => {
          finalized += 1;
        },
      };
    },
  ),
}));
vi.mock("vega-interpreter", () => ({ expressionInterpreter: () => null }));

beforeEach(() => {
  calls.length = 0;
  failWith = null;
  finalized = 0;
});

const SPEC = { mark: "bar", encoding: { x: { field: "a", type: "nominal" } } };

test("the loader refuses every address, so a spec can't fetch anything", async () => {
  for (const call of [
    () => blockedLoader.load("https://example.com/data.json"),
    () => blockedLoader.sanitize("https://example.com/image.png", {} as never),
    () => blockedLoader.http("https://example.com/data.json", {} as never),
    () => blockedLoader.file("/etc/passwd"),
  ]) {
    await expect(call()).rejects.toThrow(/can't load data/);
  }
});

test("the config takes its colours from the design tokens", () => {
  const root = document.documentElement;
  root.style.setProperty("--st-surface", "#101010");
  root.style.setProperty("--st-chart-1", "#abcdef");
  try {
    const config = chartConfig() as {
      background: string;
      range: { category: string[] };
      bar: { color: string };
    };
    expect(config.background).toBe("#101010");
    expect(config.range.category[0]).toBe("#abcdef");
    expect(config.range.category).toHaveLength(6);
    expect(config.bar.color).toBe("#abcdef");
  } finally {
    root.style.removeProperty("--st-surface");
    root.style.removeProperty("--st-chart-1");
  }
});

test("without tokens the config falls back to the light theme", () => {
  const config = chartConfig() as { background: string; range: { category: string[] } };
  expect(config.background).toBe("#ffffff");
  expect(config.range.category[0]).toBe("#1f56b3");
});

test("draws the spec with the rows, through the interpreter, with nothing it can load", async () => {
  const rows = [{ a: "x" }, { a: "y" }];
  render(<VegaChart spec={SPEC} rows={rows} theme="light" label="Chart of things" />);
  expect(screen.getByRole("img", { name: "Chart of things" })).toBeTruthy();
  await waitFor(() => expect(calls).toHaveLength(1));
  expect(calls[0]?.spec).toEqual({
    width: "container",
    height: 260,
    ...SPEC,
    data: { values: rows },
  });
  expect(calls[0]?.options).toMatchObject({
    mode: "vega-lite",
    actions: false,
    ast: true,
    loader: blockedLoader,
    tooltip: { theme: "light" },
  });
  expect(typeof calls[0]?.options.expr).toBe("function");
});

test("a thumbnail is drawn at its own size, with no legend and no tooltips", async () => {
  const spec = { ...SPEC, height: 400 };
  render(
    <VegaChart
      spec={spec}
      rows={[{ a: "x" }]}
      theme="light"
      label="Preview"
      thumbnail={{ width: 340, height: 150 }}
    />,
  );
  await waitFor(() => expect(calls).toHaveLength(1));
  expect(calls[0]?.spec).toMatchObject({
    width: 340,
    height: 150,
    autosize: { type: "fit", contains: "padding" },
    data: { values: [{ a: "x" }] },
  });
  expect(calls[0]?.options.tooltip).toBe(false);
  const config = calls[0]?.options.config as { legend: { disable: boolean }; padding: number };
  expect(config.legend.disable).toBe(true);
  expect(config.padding).toBe(4);
  // The usual config keeps its legend.
  expect((chartConfig() as { legend: { disable: boolean } }).legend.disable).toBe(false);
});

test("a facet's thumbnail gets small panels and is otherwise left alone", () => {
  const facet = {
    facet: { field: "region" },
    columns: 3,
    spec: { width: 220, height: 110, mark: "area" },
  };
  expect(thumbnailSpec(facet, { width: 340, height: 150 })).toEqual({
    ...facet,
    spec: { width: 77, height: 47, mark: "area" },
  });
  const joined = { hconcat: [{ mark: "bar" }, { mark: "line" }] };
  expect(thumbnailSpec(joined, { width: 340, height: 150 })).toBe(joined);
});

test("rows replace whatever data the spec names", async () => {
  const spec = { ...SPEC, data: { url: "https://example.com/elsewhere.json" } };
  render(<VegaChart spec={spec} rows={[{ a: "x" }]} theme="light" label="c" />);
  await waitFor(() => expect(calls).toHaveLength(1));
  expect(calls[0]?.spec.data).toEqual({ values: [{ a: "x" }] });
});

test("a new theme draws the chart again and lets go of the old one", async () => {
  const { rerender, unmount } = render(<VegaChart spec={SPEC} theme="light" label="c" />);
  await waitFor(() => expect(calls).toHaveLength(1));
  rerender(<VegaChart spec={SPEC} theme="dark" label="c" />);
  await waitFor(() => expect(calls).toHaveLength(2));
  expect(calls[1]?.options).toMatchObject({ tooltip: { theme: "dark" } });
  expect(finalized).toBe(1);
  unmount();
  expect(finalized).toBe(2);
});

test("exports come from the drawn chart", async () => {
  const chart = createRef<ChartHandle>();
  render(<VegaChart ref={chart} spec={SPEC} theme="light" label="c" />);
  await expect(chart.current?.toSvg()).rejects.toThrow(/isn't drawn yet/);
  await waitFor(() => expect(calls).toHaveLength(1));
  await waitFor(async () => expect(await chart.current?.toSvg()).toBe("<svg>chart</svg>"));
  expect(await chart.current?.toPngUrl()).toBe("data:image/png;scale=2");
});

test("a spec that can't be drawn says why", async () => {
  failWith = new Error('Invalid field type "oops"');
  const onError = vi.fn();
  render(<VegaChart spec={SPEC} theme="light" label="c" onError={onError} />);
  expect((await screen.findByRole("alert")).textContent).toBe(
    'This chart can\'t be drawn: Invalid field type "oops"',
  );
  expect(onError).toHaveBeenCalledWith('Invalid field type "oops"');
});
