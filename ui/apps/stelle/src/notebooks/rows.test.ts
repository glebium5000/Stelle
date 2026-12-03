import {
  DateDay,
  Float64,
  Int64,
  Table,
  TimestampMillisecond,
  tableToIPC,
  Utf8,
  vectorFromArray,
} from "apache-arrow";
import { expect, test } from "vitest";
import { rowsFromIpc } from "./rows";

test("rows come back as plain objects a chart can draw", () => {
  const table = new Table({
    day: vectorFromArray([new Date(Date.UTC(2026, 2, 1)), null], new DateDay()),
    at: vectorFromArray(
      [new Date(Date.UTC(2026, 2, 1, 9, 30, 5)), new Date(Date.UTC(2026, 2, 2, 0, 0, 0, 250))],
      new TimestampMillisecond(),
    ),
    n: vectorFromArray([7n, 9007199254740993n], new Int64()),
    amount: vectorFromArray([10.5, -2], new Float64()),
    label: vectorFromArray(["Rent", "2026-03-01"], new Utf8()),
  });
  const rows = rowsFromIpc(tableToIPC(table, "stream"), [
    { name: "day", type: "DATE" },
    { name: "at", type: "TIMESTAMP" },
    { name: "n", type: "BIGINT" },
    { name: "amount", type: "DOUBLE" },
    { name: "label", type: "VARCHAR" },
  ]);
  expect(rows).toEqual([
    {
      // A time on the date, so the browser reads it as local time and stays on the day.
      day: "2026-03-01T00:00:00",
      at: "2026-03-01T09:30:05",
      n: 7,
      amount: 10.5,
      label: "Rent",
    },
    {
      day: null,
      at: "2026-03-02T00:00:00.25",
      n: 9007199254740992,
      amount: -2,
      // Text that looks like a date is left as it is.
      label: "2026-03-01",
    },
  ]);
  // The same instant whatever the time zone: local midnight on the first of March.
  const parsed = new Date(String(rows[0]?.day));
  expect([parsed.getFullYear(), parsed.getMonth(), parsed.getDate(), parsed.getHours()]).toEqual([
    2026, 2, 1, 0,
  ]);
});
