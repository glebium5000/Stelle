import { type Ref, useEffect, useImperativeHandle, useRef, useState } from "react";
import type { Loader, View } from "vega";
import { cn } from "../lib/cn";
import type { Theme } from "../lib/theme";

/** What a parent can ask of a drawn chart. Both reject if the chart isn't drawn. */
export type ChartHandle = {
  toSvg: () => Promise<string>;
  /** A data URL. `scale` 2 gives a PNG twice the chart's size on screen. */
  toPngUrl: (scale?: number) => Promise<string>;
};

export type VegaChartProps = {
  /** A Vega-Lite spec, as parsed JSON. */
  spec: Record<string, unknown>;
  /** Rows to draw. They replace any `data` the spec has. */
  rows?: readonly Record<string, unknown>[];
  /** Redraws when it changes, so the chart follows the page. */
  theme: Theme;
  label: string;
  className?: string;
  ref?: Ref<ChartHandle>;
  /** Called with the problem when the spec can't be drawn, and with null once it can. */
  onError?: (message: string | null) => void;
};

const NO_LOADING =
  "Charts draw the rows of a notebook cell. They can't load data, images or links from an address.";
const refuse = () => Promise.reject(new Error(NO_LOADING));

/** A Vega loader that loads nothing: a spec can't make the browser fetch anything. */
export const blockedLoader = {
  options: {},
  sanitize: refuse,
  load: refuse,
  fileAccess: false,
  file: refuse,
  http: refuse,
} as unknown as Loader;

const FALLBACK: Record<string, string> = {
  "--st-surface": "#ffffff",
  "--st-fg": "#1b2420",
  "--st-muted": "#56635c",
  "--st-line": "#d6dcd9",
  "--st-line-strong": "#b9c2be",
  "--st-chart-1": "#1f56b3",
  "--st-chart-2": "#e0661f",
  "--st-chart-3": "#00997b",
  "--st-chart-4": "#b98300",
  "--st-chart-5": "#d2488a",
  "--st-chart-6": "#6a4ce2",
  "--st-chart-low": "#dfe9fa",
  "--st-chart-high": "#173f85",
};

function token(name: string): string {
  const value =
    typeof document === "undefined"
      ? ""
      : getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return value || FALLBACK[name] || "";
}

/** A Vega config built from the design tokens as they are right now. */
export function chartConfig(): Record<string, unknown> {
  const fg = token("--st-fg");
  const muted = token("--st-muted");
  const series = [1, 2, 3, 4, 5, 6].map((n) => token(`--st-chart-${n}`));
  const first = series[0];
  const font = '"IBM Plex Sans Variable", system-ui, sans-serif';
  const text = { labelColor: muted, titleColor: muted, labelFontSize: 11, titleFontSize: 11 };
  return {
    background: token("--st-surface"),
    font,
    padding: 8,
    title: { color: fg, fontSize: 13, fontWeight: 600, anchor: "start", offset: 10 },
    axis: {
      ...text,
      titleFontWeight: 500,
      titlePadding: 8,
      gridColor: token("--st-line"),
      domainColor: token("--st-line-strong"),
      tickColor: token("--st-line-strong"),
      labelLimit: 160,
    },
    legend: { ...text, titleFontWeight: 500, symbolType: "square" },
    header: { ...text },
    view: { stroke: "transparent" },
    range: {
      category: series,
      heatmap: [token("--st-chart-low"), token("--st-chart-high")],
      ramp: [token("--st-chart-low"), token("--st-chart-high")],
    },
    mark: { color: first },
    // A sliver of surface between neighbouring bars, so each reads as its own mark.
    bar: { color: first, cornerRadiusEnd: 2, binSpacing: 2, timeUnitBandSize: 0.9 },
    line: { color: first, strokeWidth: 2 },
    point: { color: first, filled: true, size: 40, opacity: 0.8 },
    circle: { color: first, size: 40, opacity: 0.8 },
    area: { color: first, opacity: 0.7 },
    rect: { color: first },
    // Labels on marks are text to read, and rules are guides, so neither takes a series colour.
    text: { color: fg, fontSize: 11 },
    rule: { color: muted },
    tick: { color: fg },
    boxplot: {
      box: { color: first },
      median: { color: token("--st-surface") },
      rule: { color: muted },
      outliers: { color: first, size: 16, opacity: 0.6 },
    },
  };
}

const COMPOSED = ["facet", "concat", "hconcat", "vconcat", "repeat"];

/**
 * A spec with the size a chart gets when it doesn't set one: as wide as its container
 * and 260 pixels high. A spec made of several views (facets, concatenations, repeats)
 * is left alone, because Vega-Lite sizes those from the views inside.
 */
export function sizedSpec(spec: Record<string, unknown>): Record<string, unknown> {
  if (COMPOSED.some((key) => key in spec)) return spec;
  return { width: "container", height: 260, ...spec };
}

/**
 * A Vega-Lite chart drawn with vega-embed, in the design tokens' colours. Vega is
 * loaded the first time a chart is drawn, so screens without charts don't pay for it.
 * Specs run through Vega's interpreter, not `eval`, and can't load anything.
 */
export function VegaChart({ spec, rows, theme, label, className, ref, onError }: VegaChartProps) {
  const host = useRef<HTMLDivElement>(null);
  const viewRef = useRef<View | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const onErrorRef = useRef(onError);
  onErrorRef.current = onError;

  useImperativeHandle(ref, () => {
    const view = () => {
      if (!viewRef.current) throw new Error("The chart isn't drawn yet.");
      return viewRef.current;
    };
    return {
      toSvg: async () => view().toSVG(),
      toPngUrl: async (scale = 2) => view().toImageURL("png", scale),
    };
  }, []);
  // `theme` picks the tooltip's colours, and the tokens the config reads change with it.
  useEffect(() => {
    const element = host.current;
    if (!element) return;
    let cancelled = false;
    let finalize: (() => void) | null = null;
    const report = (message: string | null) => {
      if (cancelled) return;
      setFailed(message);
      onErrorRef.current?.(message);
    };
    void (async () => {
      try {
        const [{ default: embed }, { expressionInterpreter }] = await Promise.all([
          import("vega-embed"),
          import("vega-interpreter"),
        ]);
        if (cancelled) return;
        const full = {
          ...sizedSpec(spec),
          ...(rows ? { data: { values: rows } } : {}),
        };
        const result = await embed(element, full as never, {
          mode: "vega-lite",
          actions: false,
          renderer: "svg",
          ast: true,
          expr: expressionInterpreter,
          loader: blockedLoader,
          config: chartConfig() as never,
          tooltip: { theme: theme === "dark" ? "dark" : "light" },
          logLevel: 0,
        });
        if (cancelled) {
          result.finalize();
          return;
        }
        finalize = result.finalize;
        viewRef.current = result.view;
        report(null);
      } catch (error) {
        report(error instanceof Error ? error.message : "The chart couldn't be drawn.");
      }
    })();
    return () => {
      cancelled = true;
      viewRef.current = null;
      finalize?.();
    };
  }, [spec, rows, theme]);

  return (
    <div className={cn("w-full", className)}>
      {/* Vega puts its own role and label on the element it draws in, so the name goes
          on a wrapper it doesn't touch. */}
      <div role="img" aria-label={label} className="w-full" hidden={failed !== null}>
        <div ref={host} className="w-full" />
      </div>
      {failed !== null ? (
        <p role="alert" className="text-danger text-sm">
          This chart can't be drawn: {failed}
        </p>
      ) : null}
    </div>
  );
}
