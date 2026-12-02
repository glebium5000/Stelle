/** A value as the grid receives it, after Arrow decoding. */
export type CellValue = string | number | bigint | boolean | null;

const NUMERIC =
  /^(TINYINT|SMALLINT|INTEGER|INT|BIGINT|HUGEINT|UTINYINT|USMALLINT|UINTEGER|UBIGINT|UHUGEINT|FLOAT|REAL|DOUBLE|DECIMAL|NUMERIC)\b/i;

/** Whether a DuckDB type holds numbers, which the grid right-aligns. */
export function isNumericType(type: string): boolean {
  return NUMERIC.test(type.trim());
}

/** A short, lower-case label for a DuckDB type: `decimal(18,3)`, `timestamptz`. */
export function shortType(type: string): string {
  const t = type.trim().toLowerCase();
  if (t === "timestamp with time zone") return "timestamptz";
  if (t === "time with time zone") return "timetz";
  if (t.length > 24) return `${t.slice(0, 23)}…`;
  return t;
}

/** Text for one cell. Nulls return null so the grid can show them apart from empty text. */
export function formatCell(value: CellValue | undefined): string | null {
  if (value === null || value === undefined) return null;
  if (typeof value === "number") {
    if (Number.isInteger(value)) return String(value);
    if (!Number.isFinite(value)) return String(value);
    // Up to 6 decimals, trailing zeros dropped, never exponent form for ordinary sizes.
    const abs = Math.abs(value);
    if (abs !== 0 && (abs < 1e-6 || abs >= 1e15)) return value.toExponential(6);
    return value.toFixed(6).replace(/\.?0+$/, "");
  }
  if (typeof value === "bigint") return value.toString();
  if (typeof value === "boolean") return value ? "true" : "false";
  return value;
}

/** Whether a value reads as negative, for the red-pencil tint. */
export function isNegative(value: CellValue | undefined): boolean {
  if (typeof value === "number") return value < 0;
  if (typeof value === "bigint") return value < 0n;
  if (typeof value === "string") return /^-\d/.test(value);
  return false;
}

const integer = new Intl.NumberFormat("en-GB");

/** `50000` as `50,000`. For counts in status lines, not for grid cells. */
export function formatCount(n: number): string {
  return integer.format(n);
}

/** Seconds as `0.21 s`, `12.4 s` or `3 min 05 s`. */
export function formatDuration(seconds: number): string {
  if (seconds < 10) return `${seconds.toFixed(2)} s`;
  if (seconds < 60) return `${seconds.toFixed(1)} s`;
  const minutes = Math.floor(seconds / 60);
  const rest = Math.floor(seconds % 60)
    .toString()
    .padStart(2, "0");
  return `${minutes} min ${rest} s`;
}

/** Bytes as `812 B`, `4.2 MB` and so on. */
export function formatBytes(bytes: number): string {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return unit === 0 ? `${value} ${units[0]}` : `${value.toFixed(1)} ${units[unit]}`;
}
