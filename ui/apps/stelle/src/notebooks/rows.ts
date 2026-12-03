/** Rows of a cell's output as plain objects, for charts. */

import { isNumericType } from "@stelle/ui";
import { Type, tableFromIPC } from "apache-arrow";
import { getBytes } from "../api/client";
import type { Column } from "../api/types";
import { toCell } from "../data/arrow";
import { outputPagesUrl } from "./api";

/** Charts draw at most this many rows. Aggregate in SQL to chart more. */
export const CHART_MAX_ROWS = 5000;

export type ChartRow = Record<string, string | number | boolean | null>;

/**
 * Decode an Arrow page into one object per row. Numbers come back as numbers, even
 * decimals and big integers, which the grid keeps exact: a chart needs to add them up.
 * Dates and timestamps come back as ISO text with a time on it, `2026-03-01T00:00:00`,
 * which a browser reads as local time. A bare date would be read as UTC and land on the
 * day before, west of Greenwich. The server's previews use the same form.
 */
export function rowsFromIpc(bytes: Uint8Array, columns: Column[]): ChartRow[] {
  const table = tableFromIPC(bytes);
  const fields = table.schema.fields;
  const vectors = fields.map((_, i) => table.getChildAt(i));
  const numeric = fields.map((_, i) => isNumericType(columns[i]?.type ?? ""));
  const kinds = fields.map((field) => field.type.typeId);
  const rows: ChartRow[] = [];
  for (let r = 0; r < table.numRows; r++) {
    const row: ChartRow = {};
    fields.forEach((field, i) => {
      const cell = toCell(vectors[i]?.get(r), field);
      if (cell === null) row[field.name] = null;
      else if (numeric[i] || typeof cell === "bigint") row[field.name] = Number(cell);
      else if (kinds[i] === Type.Date) row[field.name] = `${String(cell)}T00:00:00`;
      else if (kinds[i] === Type.Timestamp) row[field.name] = String(cell).replace(" ", "T");
      else row[field.name] = cell;
    });
    rows.push(row);
  }
  return rows;
}

export async function fetchChartRows(
  notebook: string,
  key: string,
  columns: Column[],
  signal?: AbortSignal,
): Promise<ChartRow[]> {
  const { bytes } = await getBytes(outputPagesUrl(notebook, key, 0, CHART_MAX_ROWS), signal);
  return rowsFromIpc(bytes, columns);
}
