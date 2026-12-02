import type { CellValue } from "@stelle/ui";
import { type DataType, type Field, type Table, Type, tableFromIPC } from "apache-arrow";

/** A decoded page: Arrow's columnar table, read cell by cell. */
export type Page = {
  offset: number;
  rowCount: number;
  get: (row: number, column: number) => CellValue;
  /** Bytes the page took on the wire, roughly what it holds in memory. */
  bytes: number;
};

export function decodePage(bytes: Uint8Array, offset: number): Page {
  const table: Table = tableFromIPC(bytes);
  const fields = table.schema.fields;
  const vectors = fields.map((_, i) => table.getChildAt(i));
  return {
    offset,
    rowCount: table.numRows,
    bytes: bytes.byteLength,
    get(row, column) {
      const vector = vectors[column];
      const field = fields[column];
      if (!vector || !field) return null;
      return toCell(vector.get(row), field);
    },
  };
}

const pad = (n: number, width = 2) => String(n).padStart(width, "0");

function isoDate(d: Date): string {
  return `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())}`;
}

function isoTimestamp(ms: number): string {
  const d = new Date(ms);
  const base = `${isoDate(d)} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}:${pad(d.getUTCSeconds())}`;
  const millis = d.getUTCMilliseconds();
  return millis ? `${base}.${pad(millis, 3).replace(/0+$/, "")}` : base;
}

/** Arrow keeps a decimal as an unscaled integer. Put the point back. */
export function scaleDecimal(unscaled: string, scale: number): string {
  if (scale <= 0) return unscaled;
  const negative = unscaled.startsWith("-");
  const digits = (negative ? unscaled.slice(1) : unscaled).padStart(scale + 1, "0");
  const whole = digits.slice(0, -scale);
  const frac = digits.slice(-scale);
  return `${negative ? "-" : ""}${whole}.${frac}`;
}

function timeOfDay(value: bigint | number, unit: number): string {
  // TimeUnit: 0 second, 1 millisecond, 2 microsecond, 3 nanosecond.
  const perSecond = [1n, 1_000n, 1_000_000n, 1_000_000_000n][unit] ?? 1n;
  const v = BigInt(value);
  const total = Number(v / perSecond);
  const frac = v % perSecond;
  const base = `${pad(Math.floor(total / 3600))}:${pad(Math.floor(total / 60) % 60)}:${pad(total % 60)}`;
  if (frac === 0n) return base;
  const digits = String(perSecond).length - 1;
  return `${base}.${frac.toString().padStart(digits, "0").replace(/0+$/, "")}`;
}

function base64(bytes: Uint8Array): string {
  let text = "";
  for (const b of bytes) text += String.fromCharCode(b);
  return `base64:${btoa(text)}`;
}

function json(value: unknown): string {
  return JSON.stringify(value, (_key, v: unknown) => {
    if (typeof v === "bigint") return v.toString();
    if (v instanceof Uint8Array) return base64(v);
    return v;
  });
}

function nested(value: unknown): unknown {
  if (value && typeof value === "object" && "toJSON" in value) {
    return (value as { toJSON: () => unknown }).toJSON();
  }
  if (value && typeof value === "object" && "toArray" in value) {
    return Array.from((value as { toArray: () => ArrayLike<unknown> }).toArray());
  }
  return value;
}

/** One Arrow value as text, number, bigint or boolean, the way DuckDB would print it. */
export function toCell(value: unknown, field: Field<DataType>): CellValue {
  if (value === null || value === undefined) return null;
  const type = field.type as DataType & { scale?: number; unit?: number };
  switch (type.typeId) {
    case Type.Decimal:
      return scaleDecimal(String(value), type.scale ?? 0);
    case Type.Date:
      return isoDate(new Date(Number(value)));
    case Type.Timestamp:
      return isoTimestamp(Number(value));
    case Type.Time:
      return timeOfDay(value as bigint | number, type.unit ?? 0);
    case Type.Binary:
    case Type.LargeBinary:
    case Type.FixedSizeBinary:
      return value instanceof Uint8Array ? base64(value) : String(value);
    case Type.Interval: {
      const parts = Array.from(value as ArrayLike<number>);
      const [months = 0, days = 0] = parts;
      const out: string[] = [];
      if (months) out.push(`${months} month${months === 1 ? "" : "s"}`);
      if (days) out.push(`${days} day${days === 1 ? "" : "s"}`);
      return out.join(" ") || json(parts);
    }
    case Type.List:
    case Type.FixedSizeList:
    case Type.LargeList:
    case Type.Struct:
    case Type.Map:
      return json(nested(value));
    default:
      break;
  }
  if (typeof value === "number" || typeof value === "bigint" || typeof value === "boolean") {
    return value;
  }
  if (typeof value === "string") return value;
  return json(nested(value));
}
