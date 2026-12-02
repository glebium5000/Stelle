import {
  Bool,
  DateDay,
  Decimal,
  Field,
  Int32,
  Int64,
  List,
  Struct,
  Table,
  TimestampMicrosecond,
  tableFromArrays,
  tableToIPC,
  Utf8,
  vectorFromArray,
} from "apache-arrow";
import { expect, test } from "vitest";
import { decodePage, scaleDecimal, toCell } from "./arrow";

test("decodes an Arrow IPC stream into cells", () => {
  const table = tableFromArrays({
    country: ["DE", "GB", null],
    n: Float64Array.from([1.5, -2, 3]),
  });
  const page = decodePage(tableToIPC(table, "stream"), 2000);
  expect(page.offset).toBe(2000);
  expect(page.rowCount).toBe(3);
  expect(page.get(0, 0)).toBe("DE");
  expect(page.get(1, 1)).toBe(-2);
  expect(page.get(2, 0)).toBeNull();
});

test("big integers stay exact", () => {
  const vector = vectorFromArray([9007199254740993n, -1n], new Int64());
  const field = new Field("id", new Int64());
  expect(toCell(vector.get(0), field)).toBe(9007199254740993n);
});

test("dates and timestamps print the way DuckDB prints them", () => {
  const day = new Field("d", new DateDay());
  expect(toCell(Date.UTC(2024, 1, 3), day)).toBe("2024-02-03");
  const ts = new Field("ts", new TimestampMicrosecond());
  expect(toCell(Date.UTC(2024, 1, 3, 4, 5, 6, 789), ts)).toBe("2024-02-03 04:05:06.789");
  expect(toCell(Date.UTC(2024, 1, 3, 4, 5, 6), ts)).toBe("2024-02-03 04:05:06");
});

test("decimals get their point back", () => {
  expect(scaleDecimal("12345", 3)).toBe("12.345");
  expect(scaleDecimal("-5", 2)).toBe("-0.05");
  expect(scaleDecimal("700", 0)).toBe("700");
  const field = new Field("amount", new Decimal(2, 12, 128));
  expect(toCell({ toString: () => "-123456" }, field)).toBe("-1234.56");
});

test("booleans, text and nested values", () => {
  expect(toCell(true, new Field("b", new Bool()))).toBe(true);
  expect(toCell("x", new Field("s", new Utf8()))).toBe("x");
  const st = new Field("st", new Struct([new Field("a", new Int32()), new Field("b", new Utf8())]));
  const tags = new Field("tags", new List(new Field("item", new Utf8())));
  const table = new Table({
    st: vectorFromArray([{ a: 7, b: "y" }], st.type),
    tags: vectorFromArray([["x", "z"]], tags.type),
  });
  expect(toCell(table.getChildAt(0)?.get(0), st)).toBe('{"a":7,"b":"y"}');
  expect(toCell(table.getChildAt(1)?.get(0), tags)).toBe('["x","z"]');
});
