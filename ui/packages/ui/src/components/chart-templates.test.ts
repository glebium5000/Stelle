// @vitest-environment node
import { readdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { parse, View } from "vega";
import { expressionInterpreter } from "vega-interpreter";
import { compile } from "vega-lite";
import { expect, test } from "vitest";
import { blockedLoader, chartConfig, sizedSpec, thumbnailSpec } from "./vega-chart";

/**
 * Every built-in chart template, drawn from its own fixture. The render cases are
 * written by `scripts/make_fixtures.py charts`: the spec with its slots filled in and
 * the rows the chart draws. A Python test keeps them in step with the templates.
 */
const CASES = join(
  dirname(fileURLToPath(import.meta.url)),
  "../../../../../tests/data/charts/fixtures/render",
);

type RenderCase = {
  template: string;
  spec: Record<string, unknown>;
  rows: Record<string, unknown>[];
};

const cases: RenderCase[] = readdirSync(CASES)
  .filter((name) => name.endsWith(".json"))
  .sort()
  .map((name) => JSON.parse(readFileSync(join(CASES, name), "utf8")) as RenderCase);

function collector() {
  const messages: string[] = [];
  const note =
    (kind: string) =>
    (...args: unknown[]) => {
      messages.push(`${kind}: ${args.map(String).join(" ")}`);
      return logger;
    };
  const logger = {
    level: () => logger,
    error: note("error"),
    warn: note("warn"),
    info: () => logger,
    debug: () => logger,
  };
  return { logger, messages };
}

const THUMB = { width: 340, height: 150 };

async function draw(
  item: RenderCase,
  { thumbnail = false } = {},
): Promise<{ svg: string; messages: string[] }> {
  const { logger, messages } = collector();
  // Headless there is no container to measure, so a fixed width stands in for it.
  const sized = thumbnail ? thumbnailSpec(item.spec, THUMB) : sizedSpec(item.spec);
  const spec = {
    ...sized,
    ...(sized.width === "container" ? { width: 640 } : {}),
    data: { values: item.rows },
  };
  const compiled = compile(spec as never, {
    config: chartConfig(thumbnail) as never,
    logger: logger as never,
  });
  // The same way the app runs a spec: through the interpreter, with nothing loadable.
  const view = new View(parse(compiled.spec, undefined, { ast: true }), {
    renderer: "none",
    loader: blockedLoader,
    logger: logger as never,
    expr: expressionInterpreter,
  });
  await view.runAsync();
  const svg = await view.toSVG();
  view.finalize();
  return { svg, messages };
}

test("there is a render case for each of the 15 built-in templates", () => {
  expect(cases.map((c) => c.template)).toHaveLength(15);
});

test.each(cases.map((c) => [c.template, c] as const))(
  "%s draws from its fixture without errors or warnings",
  async (_name, item) => {
    expect(item.rows.length).toBeGreaterThan(0);
    const { svg, messages } = await draw(item);
    expect(messages).toEqual([]);
    expect(svg).toContain("<svg");
    // Something was drawn, and no bar or cell collapsed to nothing.
    expect(svg).toMatch(/role="graphics-symbol"/);
    expect(svg).not.toMatch(/role="graphics-symbol"[^>]* d="M[-\d.,e]+h0v/);
    expect(svg).not.toContain("NaN");
    if (item.template === "waterfall") expect(svg).toContain('aria-roledescription="legend"');
  },
);

test.each(cases.map((c) => [c.template, c] as const))(
  "%s draws as a gallery thumbnail without errors or warnings",
  async (_name, item) => {
    const { svg, messages } = await draw(item, { thumbnail: true });
    expect(messages).toEqual([]);
    expect(svg).toMatch(/role="graphics-symbol"/);
    expect(svg).not.toContain("NaN");
    // A thumbnail has no legend, and one view is exactly the size asked for.
    expect(svg).not.toContain('aria-roledescription="legend"');
    if (!("facet" in item.spec)) {
      expect(svg).toMatch(/<svg[^>]* width="340" height="150"/);
    }
  },
);

test("a spec Vega-Lite complains about fails the same check", async () => {
  const bad: RenderCase = {
    template: "bad",
    spec: { mark: "bar", encoding: { x: { field: "a", type: "nominal" }, shape: { field: "a" } } },
    rows: [{ a: "one" }],
  };
  const { messages } = await draw(bad);
  expect(messages.join("\n")).toMatch(/warn/);
});

test("a chart made of several views keeps the size its views set", () => {
  const facet = { facet: { field: "a" }, spec: { mark: "bar" } };
  expect(sizedSpec(facet)).toBe(facet);
  expect(sizedSpec({ mark: "bar" })).toEqual({ width: "container", height: 260, mark: "bar" });
  expect(sizedSpec({ mark: "bar", height: 120 }).height).toBe(120);
});
