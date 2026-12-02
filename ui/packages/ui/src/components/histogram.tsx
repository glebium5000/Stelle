import { cn } from "../lib/cn";

export type HistogramBar = {
  count: number;
  /** Shown on hover, such as `100 to 598: 4,210 rows`. */
  label: string;
};

/**
 * A small bar chart of counts, for a column's distribution. Bars share one baseline
 * and scale to the tallest. The busiest bar is drawn in the accent colour, unless
 * every bar is as busy.
 */
export function Histogram({
  bars,
  label,
  className,
  height = 24,
}: {
  bars: HistogramBar[];
  label: string;
  className?: string;
  height?: number;
}) {
  const max = Math.max(0, ...bars.map((b) => b.count));
  const width = 100 / Math.max(bars.length, 1);
  const flat = bars.every((b) => b.count === max);
  return (
    <svg
      role="img"
      aria-label={label}
      viewBox={`0 0 100 ${height}`}
      preserveAspectRatio="none"
      className={cn("block w-full", className)}
      style={{ height }}
    >
      <line x1={0} x2={100} y1={height - 0.5} y2={height - 0.5} className="stroke-line" />
      {bars.map((bar, i) => {
        const h = max > 0 ? Math.max((bar.count / max) * (height - 1), bar.count > 0 ? 1 : 0) : 0;
        return (
          <rect
            // biome-ignore lint/suspicious/noArrayIndexKey: bars are positional
            key={i}
            x={i * width + width * 0.08}
            width={width * 0.84}
            y={height - 1 - h}
            height={h}
            className={bar.count === max && max > 0 && !flat ? "fill-accent" : "fill-line-strong"}
            data-count={bar.count}
          >
            <title>{bar.label}</title>
          </rect>
        );
      })}
    </svg>
  );
}
